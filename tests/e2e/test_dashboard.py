"""
Tests del dashboard en un navegador real (Playwright + Chromium).

Prueban lo que los tests de la API no ven: que el JS cargue sin errores y que
los flujos principales funcionen de punta a punta. Corren aparte:

    python -m pytest -m e2e tests/e2e

El servidor comparte datos entre tests (una sola base en memoria), así que
cada test usa datos distintos de la semilla de tests/e2e/servidor.py.
"""

import re

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import abrir, elegir_idioma, pasar_a_dev

pytestmark = pytest.mark.e2e

SECCIONES = ["inicio", "crear", "historial", "programacion", "fuentes", "clientes", "prompts", "corridas"]


def _visible(pg, seccion):
    """Si algún bloque de la sección se ve (en modo cliente hay bloques solo-dev ocultos)."""
    return pg.evaluate("""s => [...document.querySelectorAll('main [data-seccion="' + s + '"]')]
        .some(el => el.offsetParent !== null)""", seccion)


# La revisión con pasos (Revisar → Calificar → Publicar) es la de la vista Desarrollador;
# en la vista Cliente la nota se lee como documento (ver test_lectura.py).
VISTA_DEV = pytest.mark.parametrize("pagina", ["dev"], indirect=True)


def test_login_carga_el_dashboard_sin_errores(pagina):
    pagina.wait_for_load_state("networkidle")
    assert pagina.fallidos == []
    assert pagina.evaluate("typeof irASeccion === 'function' && typeof confirmar === 'function'")
    assert pagina.locator("#trusted-urls-count").inner_text() != ""


def test_navegar_por_todas_las_secciones(pagina):
    for s in SECCIONES:
        pagina.click(f'.sidebar a[data-seccion="{s}"]')
        assert pagina.url.endswith("#" + s)
        assert _visible(pagina, s), s
        otras = [o for o in SECCIONES if o != s]
        assert not any(_visible(pagina, o) for o in otras), s
    pagina.go_back()
    pagina.wait_for_function(f"location.hash === '#{SECCIONES[-2]}'")
    assert _visible(pagina, SECCIONES[-2])


def test_siempre_abre_en_inicio_y_el_logo_lleva_a_inicio(navegador, base_url):
    pg = abrir(navegador, base_url)
    try:
        # Aunque la última vez quedó en Historial y la dirección lo trae, al abrir arranca en Inicio.
        pg.evaluate("localStorage.setItem('ad-seccion', 'historial')")
        pg.goto(base_url + "/#historial")
        pg.reload()
        pg.wait_for_selector(".sidebar")
        expect(pg.locator('.nav-link[data-seccion="inicio"]')).to_have_attribute("aria-current", "page")
        assert _visible(pg, "inicio") and not _visible(pg, "historial")
        assert pg.evaluate("location.hash") == "#inicio"
        # El logo vuelve a Inicio desde cualquier sección.
        pg.click('.sidebar a[data-seccion="fuentes"]')
        assert _visible(pg, "fuentes")
        pg.click("#ir-inicio")
        expect(pg.locator('.nav-link[data-seccion="inicio"]')).to_have_attribute("aria-current", "page")
        assert _visible(pg, "inicio") and pg.evaluate("location.hash") == "#inicio"
        assert pg.errores == []
    finally:
        pg.context.close()


def test_programacion_guarda_con_boton_aparte(pagina):
    pagina.click('.sidebar a[data-seccion="programacion"]')
    barra = pagina.locator("#barra-programacion")
    assert barra.is_hidden()
    pagina.fill("#dias-scraping", "3")
    pagina.dispatch_event("#dias-scraping", "input")
    barra.wait_for(state="visible")
    barra.locator('[data-accion="descartar"]').click()
    barra.wait_for(state="hidden")
    assert pagina.input_value("#dias-scraping") == "1"

    pagina.fill("#dias-scraping", "2")
    pagina.dispatch_event("#dias-scraping", "input")
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")
    pagina.reload()
    pagina.wait_for_selector(".sidebar")
    pagina.wait_for_function("document.getElementById('dias-scraping').value === '2'")


def test_borrar_fuente_pide_confirmacion(pagina):
    pagina.click('.sidebar a[data-seccion="fuentes"]')
    fila = pagina.locator(".fuente-fila", has_text="fuente-dos.com")
    fila.wait_for()
    dialogo = pagina.locator("#confirmar")

    fila.locator(".icon-btn").click()
    dialogo.wait_for(state="visible")
    pagina.click("#confirmar-no")
    dialogo.wait_for(state="hidden")
    assert fila.count() == 1

    fila.locator(".icon-btn").click()
    dialogo.wait_for(state="visible")
    pagina.click("#confirmar-si")
    fila.wait_for(state="detached")


def test_pausar_y_activar_fuente(pagina):
    pagina.click('.sidebar a[data-seccion="fuentes"]')
    fila = pagina.locator(".fuente-fila", has_text="fuente-uno.com")
    fila.get_by_role("button", name="Pausar").click()
    pagina.locator(".fuente-fila.pausada", has_text="fuente-uno.com").wait_for()
    fila.get_by_role("button", name="Activar").click()
    pagina.locator(".fuente-fila:not(.pausada)", has_text="fuente-uno.com").wait_for()


def _abrir_nota(pg, titulo):
    pg.click('.sidebar a[data-seccion="historial"]')
    pg.click('[data-hist="generados_aprobados"]')
    pg.locator(".hist-item", has_text=titulo).click()
    pg.locator("#modal-art.open").wait_for()


@VISTA_DEV
def test_rechazar_pide_motivo_y_aprobar_cambia_el_estado(pagina):
    _abrir_nota(pagina, "Frenos")
    acciones = pagina.locator("#nota-acciones")

    acciones.get_by_role("button", name="Más").click()
    acciones.get_by_role("menuitem", name="Rechazar").click()
    pagina.locator("#confirmar").wait_for(state="visible")
    assert pagina.locator("#confirmar-valor").is_visible()
    assert pagina.is_disabled("#confirmar-si")
    pagina.fill("#confirmar-valor", "ok")
    assert pagina.is_disabled("#confirmar-si")
    pagina.click("#confirmar-no")
    pagina.locator("#confirmar").wait_for(state="hidden")

    # Con HubSpot configurado, aprobar también sube el borrador, firmado por el autor elegido.
    pagina.click("#tab-publicar")
    autor = pagina.locator("#hubspot-autor")
    autor.wait_for()
    assert autor.locator("option:checked").inner_text() == "Gaston Zelerteins"
    assert "Ana Dias" in autor.inner_text() and autor.locator("option").count() == 2   # solo los del idioma
    autor.select_option("191488460449")
    envios = []
    pagina.on("request", lambda r: envios.append(r) if r.url.endswith("/api/hubspot/enviar") else None)
    acciones.get_by_role("button", name="Aprobar y subir a HubSpot").dblclick()   # un doble clic no duplica el post
    pagina.locator("#modal-estado.aprobada").wait_for()
    # Publicar está desactivado por ahora: la acción principal es actualizar el borrador.
    expect(acciones.get_by_role("button", name="Actualizar borrador en HubSpot")).to_be_visible()
    expect(acciones.get_by_role("button", name="Publicar en HubSpot")).to_have_count(0)
    acciones.get_by_role("button", name="Más").click()
    expect(acciones.get_by_role("menuitem", name="Actualizar borrador en HubSpot")).to_be_visible()
    id_nota = pagina.evaluate("_notaActual.id")
    destino = pagina.evaluate("id => fetch('/api/hubspot/destino/notas_fase2/' + id).then(r => r.json())", id_nota)
    assert destino["autor_id"] == "191488460449"
    assert len(envios) == 1


def _volver_a_revisar(pg, titulo):
    """Los tests comparten servidor: otro pudo haber aprobado la nota."""
    pg.evaluate("""async t => {
        const d = await (await fetch('/api/historial/generados_aprobados?q=' + encodeURIComponent(t))).json();
        const it = d.items[0];
        await fetch('/api/historial/estado', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                              body: JSON.stringify({coleccion: it.coleccion, id: it.id, estado: 'borrador'})});
    }""", titulo)


@VISTA_DEV
def test_recorrido_de_revision(pagina):
    # Para revisar: abre en Revisar, con lo que necesita atención primero.
    _volver_a_revisar(pagina, "Frenos")
    _abrir_nota(pagina, "Frenos")
    lateral, acciones = pagina.locator(".modal-sidebar"), pagina.locator("#nota-acciones")
    expect(pagina.locator("#modal-titulo")).to_have_text("Frenos: la demanda sube")
    expect(pagina.locator("#modal-estado")).to_have_text("Para revisar")
    expect(lateral.locator("#tab-revisar")).to_have_attribute("aria-selected", "true")
    expect(lateral.locator("#chequeos-atencion .chequeo").first).to_contain_text("Falta la imagen destacada")
    expect(lateral.locator("#tab-revisar .paso-estado")).to_have_text("1 aviso")
    expect(lateral.locator(".paso-resumen")).to_have_text("1 punto a revisar · 1 en orden")
    # Criterios del evaluador: el dato en la fila, el detalle con "Cumple" / "No cumple".
    criterios = lateral.locator("#recorrido-evaluacion")
    expect(criterios.locator(".acordeon-dato")).to_have_text("1 de 1")
    criterios.locator("summary").click()
    expect(criterios.locator(".lista-criterios li")).to_contain_text("Estructura correcta")
    expect(criterios.locator(".criterio-estado")).to_have_text("Cumple")
    # La acción principal sigue el recorrido.
    acciones.get_by_role("button", name="Siguiente: calificar →").click()
    expect(lateral.locator("#paso-calificar")).to_be_visible()
    acciones.get_by_role("button", name="Siguiente: publicar →").click()
    expect(lateral.locator("#paso-publicar")).to_be_visible()
    expect(acciones.get_by_role("button", name="Aprobar y subir a HubSpot")).to_be_visible()
    # Flechas entre pasos, como en cualquier lista de pestañas.
    lateral.locator("#tab-publicar").focus()
    pagina.keyboard.press("ArrowLeft")
    expect(lateral.locator("#tab-calificar")).to_have_attribute("aria-selected", "true")
    # "Más": Escape cierra el menú, no la nota.
    acciones.get_by_role("button", name="Más").click()
    expect(acciones.get_by_role("menuitem", name="Copiar texto")).to_be_visible()
    pagina.keyboard.press("Escape")
    expect(acciones.get_by_role("menu")).to_be_hidden()
    expect(pagina.locator("#modal-art.open")).to_be_visible()


def test_recorrido_en_el_celular(navegador, base_url):
    pg = abrir(navegador, base_url, ancho=390, alto=844, modo="dev")
    try:
        pg.click("#menu-movil")
        _abrir_nota(pg, "Frenos")
        # Se ve la nota; el botón principal lleva a la revisión.
        expect(pg.locator("#art-body")).to_be_visible()
        expect(pg.locator(".modal-sidebar")).to_be_hidden()
        pg.locator("#nota-acciones").get_by_role("button", name="Revisar y publicar →").click()
        expect(pg.locator(".paso-panel:visible")).to_have_count(1)
        expect(pg.locator("#art-body")).to_be_hidden()
        pg.locator(".modal-vista").get_by_role("button", name="Nota").click()
        expect(pg.locator("#art-body")).to_be_visible()
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert pg.errores == []
    finally:
        pg.context.close()


@VISTA_DEV
def test_vista_previa_de_la_nota(pagina):
    _abrir_nota(pagina, "Marketplaces")
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    previa = pagina.locator(".previa")
    previa.wait_for()
    assert "Marketplaces y catálogo" in previa.locator("h1").inner_text()
    assert pagina.locator(".previa-url").inner_text().startswith("/")
    pagina.get_by_role("button", name="Volver al texto").click()
    previa.wait_for(state="detached")


def test_buscar_ahora_encola_y_termina(pagina):
    pagina.click('.sidebar a[data-seccion="programacion"]')
    pagina.click("#btn-runnow")
    pagina.click('.sidebar a[data-seccion="corridas"]')
    pagina.locator("#corridas-recientes .estado-chip.ok").first.wait_for(timeout=20000)
    assert pagina.is_enabled("#btn-runnow")


@pytest.mark.parametrize("modo", ["cliente", "dev"])
def test_celular_sin_scroll_horizontal(navegador, base_url, modo):
    pg = abrir(navegador, base_url, modo=modo, ancho=390, alto=844)
    for s in SECCIONES:
        pg.evaluate(f"irASeccion('{s}')")
        ancho = pg.evaluate("document.documentElement.scrollWidth")
        assert ancho <= 390, f"{s} ({modo}): {ancho}px"
    assert pg.errores == []
    pg.context.close()


def test_api_paga_solo_desde_el_proveedor_de_desarrollador(pagina):
    # El interruptor de API paga ya no está en la barra lateral: se elige como
    # proveedor en la vista Desarrollador. El POST se intercepta para no dejar
    # el servidor compartido de los tests con otro proveedor.
    assert pagina.locator("#modo-pago-btn").count() == 0
    pedidos = []

    def cambiar(ruta):
        if ruta.request.method != "POST":
            return ruta.continue_()
        pedidos.append(ruta.request.post_data_json)
        ruta.fulfill(json={"success": True, "provider": "paga", "model": "modelo-e2e"})

    pagina.route("**/api/providers", cambiar)
    pasar_a_dev(pagina)
    pagina.click("#confirmar-si")
    # Cuesta plata: pide confirmación, y cancelar no cambia nada.
    pagina.click("#prov-paga")
    expect(pagina.locator("#confirmar-titulo")).to_contain_text("API paga")
    pagina.click("#confirmar-no")
    assert pedidos == [] and "active" not in (pagina.locator("#prov-paga").get_attribute("class") or "")
    pagina.click("#prov-paga")
    pagina.click("#confirmar-si")
    pagina.wait_for_selector("#prov-paga.active")
    assert pedidos == [{"provider": "paga"}]
    assert "active" not in (pagina.locator("#prov-local").get_attribute("class") or "")


def test_cancelar_la_nota_en_curso(pagina):
    # Corrida simulada por HTTP: no se genera nada de verdad.
    estado = {"e": "en_curso"}
    cancelados = []
    pedidos = []

    def generar(ruta):
        pedidos.append(ruta.request.post_data_json)
        ruta.fulfill(json={"success": True, "id": "g1", "estado": "pendiente"})

    pagina.route("**/api/corridas/generacion", generar)
    pagina.route("**/api/corridas/g1/log?*", lambda r: r.fulfill(
        json={"success": True, "lineas": [], "siguiente": 0, "estado": estado["e"]}))

    def cancelar(ruta):
        cancelados.append(ruta.request.method)
        estado["e"] = "cancelada"
        ruta.fulfill(json={"success": True, "estado": "cancelando"})

    pagina.route("**/api/corridas/g1/cancelar", cancelar)
    pagina.locator('.nav-link[data-seccion="crear"]').click()
    boton = pagina.locator("#btn-f2-cancelar")
    expect(boton).to_be_hidden()
    pagina.locator("#f2-categorias-grid .toggle-item").first.click()
    pagina.click("#btn-f2-generar")
    expect(boton).to_be_enabled()
    boton.click()
    pagina.click("#confirmar-si")
    expect(pagina.locator("#f2-status")).to_contain_text("cancelada", timeout=10000)
    expect(boton).to_be_hidden()
    assert cancelados == ["POST"]
    assert 'idioma' not in pedidos[0]  # Se conserva el contrato de generación existente.
    assert pagina.locator('#f2-pasos .fallo, #f2-pasos .actual').count() == 0
    expect(pagina.locator('#f2-pasos [data-paso="6"]')).to_be_hidden()


@VISTA_DEV
def test_calificar_una_nota_alimenta_la_calibracion(pagina):
    _abrir_nota(pagina, "Rotación de stock")
    lateral = pagina.locator(".modal-sidebar")
    # Aprobada y sin calificar: abre en el paso Calificar.
    expect(lateral.locator("#tab-calificar")).to_have_attribute("aria-selected", "true")
    # Lo que se revisó al generarla, en el paso Revisar: titular a la vista, detalle a pedido.
    lateral.locator("#tab-revisar").click()
    datos = lateral.locator("#chequeo-datos")
    expect(datos).to_contain_text("2 de 3 datos aparecen en las noticias")
    datos.get_by_role("button", name="Ver detalle").click()
    expect(datos.locator(".revision-lista.mal")).to_contain_text("US$ 80 millones")
    estilo = lateral.locator("#chequeo-estilo")
    estilo.get_by_role("button", name="Ver detalle").click()
    expect(estilo.locator(".tabla-revision")).to_contain_text("rotación de stock")
    lineamientos = lateral.locator("#chequeo-lineamientos")
    lineamientos.get_by_role("button", name="Ver detalle").click()
    expect(lineamientos).to_contain_text("Se corrigió porque falló en")
    expect(lateral.locator("#chequeo-imagen")).to_contain_text("1 no servía para la nota")
    # "Cómo se generó": filas con su dato a la vista; el detalle se abre al tocarlas.
    generacion = lateral.locator("#recorrido-generacion")
    costo = generacion.locator(".acordeon-item", has_text="Costo de esta nota")
    expect(costo.locator(".acordeon-dato")).to_have_text("USD 0,231")
    costo.locator("summary").click()
    expect(costo.locator(".tabla-costo tr", has_text="Redacción")).to_contain_text("USD 0,18")
    plan = generacion.locator(".acordeon-item", has_text="Plan de la nota")
    expect(plan.locator(".acordeon-dato")).to_have_text("2 secciones")
    plan.locator("summary").click()
    expect(plan.locator(".lista-plan")).to_contain_text("Qué pasó")

    lateral.locator("#tab-calificar").click()
    calificar = lateral.locator(".calificar")
    calificar.wait_for()
    assert calificar.get_by_role("button", name="Guardar calificación").is_disabled()
    calificar.locator('.estrella[data-n="2"]').click()
    calificar.locator('[data-etiqueta="muy_larga"]').click()
    pagina.fill("#calificar-comentario", "El cierre repite la introducción")
    calificar.get_by_role("button", name="Guardar calificación").click()
    pagina.locator("#calificar-estado", has_text="Guardada").wait_for()
    # Guardada: el formulario queda vacío y el recuadro marca el éxito.
    expect(calificar).to_have_class(re.compile(r"\bexito\b"))
    expect(pagina.locator("#calificar-comentario")).to_have_value("")
    expect(calificar.locator(".estrella.on")).to_have_count(0)
    expect(calificar.locator('[data-etiqueta][aria-pressed="true"]')).to_have_count(0)

    pagina.keyboard.press("Escape")
    pagina.locator(".hist-item", has_text="Rotación de stock").locator(".badge-estrellas:not(.badge-ia)").wait_for()
    panel = pagina.locator("#calibracion-panel")
    expect(panel.locator("#calibracion-resumen")).to_contain_text("1 nota calificada")
    panel.locator("summary").click()
    expect(panel.locator("#calibracion-cuerpo")).to_contain_text("El cierre repite la introducción")


@VISTA_DEV
def test_calificacion_de_la_ia_en_su_apartado(pagina):
    # En la lista, como las estrellas de una persona, con la marca IA (6/10 = 3 de 5).
    pagina.click('.sidebar a[data-seccion="historial"]')
    pagina.click('[data-hist="generados_aprobados"]')
    insignia = pagina.locator(".hist-item", has_text="Rotación de stock").locator(".badge-ia")
    expect(insignia).to_have_text("IA★★★☆☆")
    expect(insignia).to_have_attribute("title", "Calificación de la IA: 6/10")
    expect(pagina.locator(".hist-item", has_text="Frenos").locator(".badge-ia")).to_have_count(0)
    _abrir_nota(pagina, "Rotación de stock")
    lateral = pagina.locator(".modal-sidebar")
    # En el paso Calificar, a la vista y sin botón para pedirla.
    lateral.locator("#tab-calificar").click()
    critica = lateral.locator(".critica-ia")
    expect(critica).to_contain_text("Calificación de la IA")
    expect(critica.locator(".critica-puntaje")).to_have_text("6/10")
    expect(critica).to_contain_text("mezcla voseo y tuteo")
    expect(critica.locator(".critica-aspectos li")).to_have_count(4)
    expect(critica.locator(".btn")).to_have_count(0)
    # Los primeros errores a la vista; el resto, con un clic.
    expect(critica.locator(".critica-errores li:visible")).to_have_count(3)
    expect(critica.locator(".critica-errores li").first).to_contain_text("Descubrí cómo ordenar el stock")
    critica.get_by_role("button", name="Ver 1 más").click()
    expect(critica.locator(".critica-errores li:visible")).to_have_count(4)
    # La calificación de las personas sigue en su lugar, debajo.
    calificar = lateral.locator(".calificar")
    expect(calificar.get_by_role("button", name="Guardar calificación")).to_be_visible()
    expect(calificar.locator(".critica-ia")).to_have_count(0)
    assert critica.bounding_box()["y"] < calificar.bounding_box()["y"]
    pagina.keyboard.press("Escape")

    # Una nota sin revisión la pide sola al abrirse, una vez.
    pedidos = []

    def responder(ruta):
        pedidos.append(ruta.request.post_data_json)
        pagina.wait_for_timeout(300)
        ruta.fulfill(json={"success": True, "critica": {
            "puntaje": 9, "resumen": "Bien escrita.", "aspectos": {"gramatica": 9}, "errores": [],
            "fecha": "2026-10-20T10:00:00+00:00"}})
    pagina.route("**/api/historial/critica", responder)
    _abrir_nota(pagina, "Frenos")
    lateral.locator("#tab-calificar").click()
    critica = lateral.locator(".critica-ia")
    expect(critica.locator(".critica-puntaje")).to_have_text("9/10")
    expect(critica).to_contain_text("No encontró errores de redacción.")
    assert len(pedidos) == 1 and pedidos[0]["coleccion"] == "notas_fase2" and pedidos[0]["id"]


@VISTA_DEV
def test_la_calificacion_de_la_ia_sigue_el_idioma_del_dashboard(pagina):
    pedidos = []

    def traducir(ruta):
        pedidos.append(ruta.request.post_data_json)
        ruta.fulfill(json={"success": True, "traduccion": {
            "resumen": "Concrete hook, but it mixes voseo and tuteo.",
            "problemas": ["Uses tú in a voseo article.", "Repeated eight times.", "Missing accent.", "Weak ending."]}})
    pagina.route("**/api/historial/critica/traduccion", traducir)
    lateral = pagina.locator(".modal-sidebar")
    critica = lateral.locator(".critica-ia")
    # En español no hace falta traducir: la crítica se escribe en español.
    _abrir_nota(pagina, "Rotación de stock")
    lateral.locator("#tab-calificar").click()
    expect(critica).to_contain_text("mezcla voseo y tuteo")
    assert pedidos == []
    pagina.keyboard.press("Escape")
    # En inglés, lo que explica la IA se traduce; la cita y su corrección quedan como en la nota.
    pagina.locator(".header").get_by_role("button", name="EN").click()
    pagina.locator(".hist-item", has_text="Rotación de stock").click()
    lateral.locator("#tab-calificar").click()
    expect(critica.locator(".critica-resumen")).to_have_text("Concrete hook, but it mixes voseo and tuteo.")
    primero = critica.locator(".critica-errores li").first
    expect(primero).to_contain_text("Uses tú in a voseo article.")
    expect(primero).to_contain_text("Descubrí cómo ordenar el stock")
    assert [p["idioma"] for p in pedidos] == ["en"]
    pagina.keyboard.press("Escape")
    pagina.locator(".header").get_by_role("button", name="ES").click()


@VISTA_DEV
def test_si_la_ia_no_puede_revisar_lo_dice_en_el_apartado(pagina):
    pagina.route("**/api/historial/critica", lambda r: r.fulfill(
        status=503, json={"success": False, "error": "Proveedor de IA no disponible para criticar la nota."}))
    _abrir_nota(pagina, "Frenos")
    critica = pagina.locator(".modal-sidebar .critica-ia")
    expect(critica).to_contain_text("No se pudo revisar la redacción: Proveedor de IA no disponible")
    expect(critica).to_contain_text("Se vuelve a intentar la próxima vez que abras la nota.")


def test_tablero_de_desarrollador(pagina):
    tablero = pagina.locator(".tablero-dev")
    expect(tablero).to_be_hidden()          # en la vista Cliente no aparece
    # Cambiar de vista pide confirmación; cancelar deja todo como estaba.
    pasar_a_dev(pagina)
    expect(pagina.locator("#confirmar-titulo")).to_have_text("¿Pasar a la vista Desarrollador?")
    pagina.click("#confirmar-no")
    assert pagina.evaluate("document.documentElement.getAttribute('data-modo')") == "cliente"
    expect(tablero).to_be_hidden()
    pasar_a_dev(pagina)
    pagina.click("#confirmar-si")
    expect(tablero).to_be_visible()
    expect(pagina.locator("#g-articulos svg")).to_be_visible()
    expect(pagina.locator("#g-notas svg")).to_be_visible()
    expect(pagina.locator("#tc-art-cifra")).to_contain_text("guardados")
    expect(pagina.locator("#g-corridas .corrida-metrica")).to_have_count(2)
    # Cambiar el período vuelve a pedir las métricas con esa cantidad de días.
    with pagina.expect_response(lambda r: "/api/metricas?dias=7" in r.url):
        pagina.click('#tablero-periodo button[data-dias="7"]')
    expect(pagina.locator("#tablero-periodo button[data-dias='7']")).to_have_attribute("aria-checked", "true")


def test_el_largo_de_la_nota_se_guarda(pagina):
    pagina.click('.sidebar a[data-seccion="crear"]')
    pagina.select_option("#f2-largo", "corto")
    barra = pagina.locator("#barra-crear")
    barra.wait_for(state="visible")
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")
    pagina.reload()
    pagina.click('.sidebar a[data-seccion="crear"]')
    expect(pagina.locator("#f2-largo")).to_have_value("corto")
    pagina.select_option("#f2-largo", "medio")
    pagina.locator("#barra-crear").locator('[data-accion="guardar"]').click()


@VISTA_DEV
def test_elegir_la_foto_de_una_noticia_como_imagen_destacada(pagina):
    from tests.e2e.servidor import FOTO_E2E
    _abrir_nota(pagina, "Marketplaces")
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    pagina.locator(".previa").wait_for()
    expect(pagina.locator(".previa-sin-imagen")).to_be_visible()
    pagina.get_by_role("button", name="Mercado Libre suma catálogo").click()
    imagen = pagina.locator("img.previa-imagen")
    imagen.wait_for()
    assert imagen.get_attribute("src") == FOTO_E2E
    expect(pagina.locator(".previa-foto.elegida")).to_have_count(1)
    expect(pagina.locator(".previa-fotos-bloque")).to_contain_text("Mercado Libre suma catálogo")
    # También se ve en el panel lateral al abrir la nota, con la noticia de donde sale.
    pagina.keyboard.press("Escape")
    _abrir_nota(pagina, "Marketplaces")
    expect(pagina.locator(".revision-imagen")).to_have_attribute("src", FOTO_E2E)
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    pagina.locator(".previa").wait_for()
    pagina.get_by_role("button", name="Quitar imagen").click()
    pagina.locator(".previa-sin-imagen").wait_for()


@VISTA_DEV
def test_la_revision_muestra_idiomas_citas_y_la_foto_descartada_por_la_ia(pagina):
    _abrir_nota(pagina, "Rotación de stock")
    lateral = pagina.locator(".modal-sidebar")
    lateral.locator("#tab-revisar").click()
    lateral.locator("#recorrido-generacion summary", has_text="Citas a AfterDrive").click()
    expect(lateral).to_contain_text("Cita 1 nota(s) de AfterDrive by Alephee:")
    expect(lateral.get_by_role("link", name="Catálogo y fitment")).to_have_attribute(
        "href", "https://afterdrive.alephee.com/es/blog/catalogo")
    lateral.locator("#tab-publicar").click()
    expect(lateral).to_contain_text("Sin imagen: la IA descartó las fotos de las noticias.")


@VISTA_DEV
def test_la_revision_explica_cuando_no_se_pudieron_evaluar_las_fotos(pagina):
    def sin_evaluacion(r):
        respuesta = r.fetch()
        d = respuesta.json()
        d["nota"].pop("imagen", None)
        d["nota"]["imagenes_cuerpo"] = []
        d["nota"]["imagen_eleccion"] = {
            "metodo": "sin-evaluar", "cantidad": 0,
            "motivo": "No se agregaron fotos sin evaluar: no se pudo comprobar su relación con la nota."}
        r.fulfill(response=respuesta, json=d)

    pagina.route("**/api/fase2/notas/*", sin_evaluacion)
    _abrir_nota(pagina, "Rotación de stock")
    lateral = pagina.locator(".modal-sidebar")
    lateral.locator("#tab-publicar").click()
    expect(lateral).to_contain_text("No se agregaron fotos sin evaluar.")
    expect(lateral).to_contain_text("no se pudo comprobar su relación con la nota")
    expect(lateral).not_to_contain_text("ninguna noticia de la nota tenía foto")
    expect(lateral.locator("img.revision-imagen")).to_have_count(0)
    otros = lateral.locator(".revision-bloque", has_text="Otros idiomas")
    expect(otros).to_contain_text("Borrador en HubSpot, vinculado al original")
    expect(otros).to_contain_text("la traducción al inglés vino cortada")
    otros.get_by_role("button", name="Ver traducción").click()
    expect(otros.locator(".revision-traduccion-texto")).to_contain_text("Texto em português")
    expect(otros.get_by_role("button", name="Volver a subir las traducciones")).to_be_visible()


@VISTA_DEV
def test_publicar_muestra_la_destacada_y_las_dos_del_texto(pagina):
    _abrir_nota(pagina, "Baterías en el mostrador")
    pagina.locator("#tab-publicar").click()
    lateral = pagina.locator(".modal-sidebar")
    expect(lateral.locator(".revision-bloque", has_text="Imagen destacada").locator("img")).to_have_attribute(
        "src", "https://s.com/fotos/bateria.jpg")
    cuerpo = lateral.locator(".revision-bloque", has_text="Imágenes en el texto")
    expect(cuerpo.locator("img")).to_have_count(2)
    expect(cuerpo.get_by_role("link", name="El mostrador vende más")).to_have_attribute("href", "https://s.com/mos")
    # El epígrafe, en el idioma de la nota (sin `idioma` guardado, el de sus regiones: español); la que no lo tiene lo avisa.
    expect(cuerpo.locator(".revision-epigrafe")).to_have_text("Stock de baterías listo para el mostrador")
    expect(cuerpo.locator("figure").nth(1)).to_contain_text("Sin epígrafe")


def _cambiar_desde_afuera(pg, contenido):
    """Otra persona edita la nota abierta (por la API, sin tocar esta pestaña)."""
    assert pg.evaluate("""c => fetch('/api/historial/contenido', {method: 'PATCH', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({coleccion: 'notas_fase2', id: _notaActual.id, contenido: c})}).then(r => r.ok)""", contenido)


@VISTA_DEV
def test_la_nota_y_la_lista_se_actualizan_sin_refrescar(pagina):
    _abrir_nota(pagina, "Baterías en el mostrador")
    pagina.locator("#tab-publicar").click()
    pagina.evaluate("refrescarVivo()")   # lo mismo que hace solo cada 10 s
    expect(pagina.locator("#nota-cambio")).to_have_count(0)   # nada cambió
    # Otra persona la edita: se avisa, sin repintar debajo tuyo.
    _cambiar_desde_afuera(pagina, "# Baterías: cambió otra persona\n\n" + "Texto nuevo. " * 30)
    pagina.evaluate("refrescarVivo()")
    expect(pagina.locator("#nota-cambio")).to_contain_text("Esta nota cambió mientras la mirabas.")
    expect(pagina.locator("#modal-titulo")).to_have_text("Baterías en el mostrador")
    pagina.locator("#nota-cambio").get_by_role("button", name="Actualizar").click()
    expect(pagina.locator("#modal-titulo")).to_have_text("Baterías: cambió otra persona")
    expect(pagina.locator("#nota-texto")).to_contain_text("Texto nuevo.")
    expect(pagina.locator("#nota-cambio")).to_have_count(0)
    expect(pagina.locator("#tab-publicar")).to_have_attribute("aria-selected", "true")   # sigue en el mismo paso
    # Lo que cambiás vos desde esta pestaña no se avisa como ajeno.
    pagina.locator("#tab-calificar").click()
    pagina.locator(".calificar .estrella[data-n='4']").click()
    pagina.locator("#calificar-guardar").click()
    expect(pagina.locator("#calificar-estado")).to_contain_text("Guardada")
    pagina.evaluate("refrescarVivo()")
    pagina.evaluate("refrescarVivo()")
    expect(pagina.locator("#nota-cambio")).to_have_count(0)
    # La lista del historial muestra el título nuevo sola.
    pagina.keyboard.press("Escape")
    pagina.evaluate("refrescarVivo()")
    expect(pagina.locator(".hist-item", has_text="Baterías: cambió otra persona")).to_be_visible()


@VISTA_DEV
def test_imagen_desde_la_computadora(pagina):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    _abrir_nota(pagina, "Frenos")
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    zona = pagina.locator("#zona-imagen")
    expect(zona).to_contain_text("Arrastrá una imagen acá")
    # Un archivo que no es imagen no se manda.
    pagina.set_input_files("#archivo-imagen", files=[{"name": "nota.txt", "mimeType": "text/plain", "buffer": b"hola"}])
    expect(pagina.locator(".toast", has_text="JPG, PNG, WebP o GIF")).to_be_visible()
    # Una imagen elegida desde la computadora queda como destacada en la vista previa.
    pagina.set_input_files("#archivo-imagen", files=[{"name": "frenos.png", "mimeType": "image/png", "buffer": png}])
    expect(pagina.locator(".previa-imagen")).to_have_attribute("src", re.compile(r"^/api/imagenes/[0-9a-f]{24}$"))
    src = pagina.locator(".previa-imagen").get_attribute("src")
    assert pagina.evaluate("u => fetch(u).then(r => r.status)", src) == 200
    # Y el recorrido ya no la marca como faltante.
    pagina.get_by_role("button", name="Volver al texto").click()
    pagina.locator("#tab-revisar").click()
    expect(pagina.locator("#chequeo-imagen")).to_contain_text("Tiene imagen destacada.")
    # Arrastrar también funciona.
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    expect(zona).to_be_visible()
    pagina.evaluate("""png => {
        const dt = new DataTransfer();
        dt.items.add(new File([new Uint8Array(png)], 'otra.png', {type: 'image/png'}));
        const zona = document.getElementById('zona-imagen');
        zona.dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
    }""", list(png))
    expect(pagina.locator(".previa-imagen")).not_to_have_attribute("src", src)


@VISTA_DEV
def test_elegir_imagen_abre_el_selector_y_la_deja_en_la_nota(pagina):
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    # Los tests comparten servidor: se arranca sin imagen.
    pagina.evaluate("""async () => {
        const d = await (await fetch('/api/historial/generados_aprobados?q=Rotación')).json();
        const it = d.items[0];
        await fetch('/api/historial/imagen', {method: 'PATCH', headers: {'Content-Type': 'application/json'},
                                              body: JSON.stringify({coleccion: it.coleccion, id: it.id, url: ''})});
    }""")
    _abrir_nota(pagina, "Rotación de stock")
    lateral = pagina.locator(".modal-sidebar")
    lateral.locator("#tab-revisar").click()
    with pagina.expect_file_chooser() as elegido:
        lateral.locator("#chequeo-imagen").get_by_role("button", name="Elegir imagen").click()
    elegido.value.set_files([{"name": "foto.png", "mimeType": "image/png", "buffer": png}])
    # Queda en Publicar, a la vista, y Revisar ya no la marca como faltante.
    expect(lateral.locator("#paso-publicar")).to_be_visible()
    expect(lateral.locator("#paso-publicar .revision-imagen")).to_have_attribute("src", re.compile(r"^/api/imagenes/[0-9a-f]{24}$"))
    expect(lateral.locator("#paso-publicar")).to_contain_text("Subida desde la computadora: foto.png.")
    expect(lateral.locator("#chequeo-imagen")).to_contain_text("Tiene imagen destacada.")
    # También se puede arrastrar sobre el bloque de Publicar.
    src = lateral.locator("#paso-publicar .revision-imagen").get_attribute("src")
    pagina.evaluate("""png => {
        const dt = new DataTransfer();
        dt.items.add(new File([new Uint8Array(png)], 'otra.png', {type: 'image/png'}));
        document.getElementById('zona-imagen-publicar').dispatchEvent(new DragEvent('drop', {dataTransfer: dt, bubbles: true, cancelable: true}));
    }""", list(png))
    expect(lateral.locator("#paso-publicar .revision-imagen")).not_to_have_attribute("src", src)


@VISTA_DEV
def test_la_vista_previa_marca_las_fotos_que_la_ia_descarto(pagina):
    _abrir_nota(pagina, "Marketplaces")
    pagina.locator("#nota-acciones").get_by_role("button", name="Vista previa").click()
    pagina.locator(".previa").wait_for()
    descartada = pagina.locator(".previa-foto.descartada")
    expect(descartada).to_have_count(1)
    expect(descartada).to_contain_text("IA: no apta")
    assert "Es un banner publicitario." in descartada.get_attribute("title")


def test_recorrido_guiado_la_primera_vez_y_desde_ayuda(navegador, base_url):
    # Contexto propio: abrir() marca el recorrido como visto en cada carga.
    from tests.e2e.conftest import _SIN_CDN, CLAVE, USUARIO
    ctx = navegador.new_context(viewport={"width": 1366, "height": 900}, locale="es-AR")
    ctx.add_init_script(f"sessionStorage.setItem('ad-modo','cliente');{_SIN_CDN}")
    pg = ctx.new_page()
    pg.errores = []
    pg.on("pageerror", lambda e: pg.errores.append(str(e)))
    pg.goto(base_url + "/")
    pg.fill("#usuario", USUARIO)
    pg.fill("#password", CLAVE)
    pg.keyboard.press("Enter")
    globo = pg.locator(".tour-globo")
    globo.wait_for()                                       # primera vez: arranca solo
    assert "Bienvenido" in globo.inner_text() and globo.get_attribute("role") == "dialog"

    # El primer paso deja elegir el idioma antes de seguir.
    selector = globo.locator(".selector-idioma")
    selector.get_by_role("button", name="PT").click()
    expect(pg.locator("#tour-titulo")).to_have_text("Bem-vindo ao AfterDrive Intelligence")
    expect(pg.locator("#tour-siguiente")).to_have_text("Próximo")
    selector.get_by_role("button", name="ES").click()
    expect(pg.locator("#tour-titulo")).to_have_text("Bienvenido a AfterDrive Intelligence")
    vistos, secciones = [], set()
    for _ in range(40):
        vistos.append(pg.locator("#tour-titulo").inner_text())
        secciones.add(pg.evaluate("location.hash"))
        if pg.locator("#tour-siguiente").inner_text() == "Terminar":
            break
        pg.click("#tour-siguiente")
        pg.wait_for_function("(t) => document.getElementById('tour-titulo').textContent !== t", arg=vistos[-1])
    assert vistos[-1] == "Listo" and "Proveedor de IA" not in vistos     # en vista Cliente se saltea
    assert {"#inicio", "#crear", "#historial"} <= secciones
    assert len(vistos) == 7
    pg.click("#tour-siguiente")
    globo.wait_for(state="detached")
    assert pg.evaluate("localStorage.getItem('ad-tour-visto')") == "1"
    pg.reload()
    pg.wait_for_selector(".sidebar")
    pg.wait_for_timeout(1000)
    assert pg.locator(".tour-globo").count() == 0        # la segunda vez no

    # Ayuda -> Repetir el tutorial; Esc lo cierra.
    pg.click("#ayuda-btn")
    pg.get_by_role("menuitem", name="Repetir el tutorial").click()
    globo.wait_for()
    pg.keyboard.press("Escape")
    globo.wait_for(state="detached")
    assert pg.errores == []
    pg.context.close()


def test_ayuda_abre_la_documentacion(pagina):
    pagina.click("#ayuda-btn")
    with pagina.context.expect_page() as nueva:
        pagina.get_by_role("menuitem", name="Ver la documentación").click()
    doc = nueva.value
    doc.wait_for_load_state()
    assert doc.url.endswith("/ayuda")
    expect(doc.locator("#ayuda-doc")).to_contain_text("Guía de uso")
    expect(doc.locator(".ayuda-indice")).to_contain_text("Documentación técnica")
    doc.locator(".ayuda-indice a", has_text="Pipelines").click()
    expect(doc.locator("#ayuda-doc")).to_contain_text("Pipelines")
    assert doc.url.endswith("#03-pipelines")


def test_idioma_desde_el_login_y_el_encabezado(navegador, base_url):
    from tests.e2e.conftest import _SIN_CDN, CLAVE, USUARIO
    ctx = navegador.new_context(viewport={"width": 1366, "height": 900}, locale="es-AR")
    ctx.add_init_script(f"localStorage.setItem('ad-tour-visto','1');sessionStorage.setItem('ad-modo','cliente');{_SIN_CDN}")
    pg = ctx.new_page()
    pg.errores = []
    pg.on("pageerror", lambda e: pg.errores.append(str(e)))
    pg.goto(base_url + "/")
    pg.locator(".idiomas").get_by_role("button", name="EN").click()      # antes de entrar
    expect(pg.locator("#entrar")).to_have_text("Sign in")
    pg.fill("#usuario", USUARIO)
    pg.fill("#password", CLAVE)
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".sidebar")
    nav = pg.locator(".nav-lista")
    expect(nav).to_contain_text("Create post")
    expect(nav).to_contain_text("History")
    assert pg.evaluate("document.documentElement.lang") == "en"

    # Desde el encabezado, a portugués; queda elegido al recargar.
    elegir_idioma(pg, "pt")
    expect(nav).to_contain_text("Criar post")
    pg.reload()
    pg.wait_for_selector(".sidebar")
    expect(nav).to_contain_text("Histórico")
    assert pg.locator(".selector-idioma [data-idioma='pt']").get_attribute("aria-pressed") == "true"

    # Lo que el JS pinta después también sale traducido.
    pg.goto(base_url + "/#crear")
    expect(pg.locator("#btn-f2-generar")).to_contain_text("Gerar post")

    # La guía de uso llega en el idioma elegido.
    pg.goto(base_url + "/ayuda")
    expect(pg.locator("#ayuda-doc")).to_contain_text("Guia de uso")
    expect(pg.locator(".ayuda-cabecera")).to_contain_text("Voltar ao dashboard")
    pg.locator(".ayuda-cabecera").get_by_role("button", name="EN").click()
    expect(pg.locator("#ayuda-doc")).to_contain_text("User guide")

    # Y de vuelta a español, sin restos.
    pg.locator(".ayuda-cabecera").get_by_role("button", name="ES").click()
    expect(pg.locator("#ayuda-doc")).to_contain_text("Guía de uso")
    expect(pg.locator(".ayuda-cabecera")).to_contain_text("Volver al dashboard")
    assert pg.errores == []
    ctx.close()


def test_aprobar_y_subir_aparece_en_cada_nota_aunque_falte_el_token(navegador, base_url):
    # El botón de HubSpot está en todas las notas. Sin token, el bloque de la revisión lo dice.
    pg = abrir(navegador, base_url, modo="dev")
    pg.context.route("**/api/hubspot/estado", lambda r: r.fulfill(json={"success": True, "configurado": False}))
    pg.reload()
    pg.wait_for_selector(".sidebar")
    _abrir_nota(pg, "Frenos")
    pg.click("#tab-publicar")
    expect(pg.locator("#nota-acciones button", has_text="HubSpot").first).to_be_visible()
    expect(pg.locator(".revision-bloque", has_text="Publicación en HubSpot")).to_contain_text("falta HUBSPOT_TOKEN")
    assert pg.errores == []
    pg.context.close()


def test_prompt_editable_borrador_revision_y_aprobacion(pagina):
    pg = pagina
    pg.click('.sidebar a[data-seccion="prompts"]')
    pg.click('#prompts-lista .prompts-item[data-clave="seo"]')
    expect(pg.locator("#pe-titulo")).to_have_text("SEO")
    expect(pg.locator("#pe-estado")).to_contain_text("Activa")
    # Se ve el prompt completo, con la pieza elegida resaltada; Editar la abre en su lugar.
    expect(pg.locator(".pa-bloque.elegido")).to_contain_text("## SEO")
    expect(pg.locator("#pe-texto")).to_be_hidden()
    pg.click("#pe-editar")
    expect(pg.locator(".pa-bloque.elegido #pe-texto")).to_be_visible()
    original = pg.input_value("#pe-texto")

    # Un texto inválido no se puede enviar.
    pg.fill("#pe-texto", "Sin título")
    expect(pg.locator("#pe-validacion .err")).to_contain_text("título")
    expect(pg.locator("#pe-enviar")).to_be_disabled()

    # Válido: se envía (guarda solo el borrador) y queda en revisión.
    pg.fill("#pe-texto", original + "\n- Regla e2e.")
    pg.fill("#pe-motivo", "prueba e2e")
    expect(pg.locator("#pe-validacion .ok")).to_be_visible()
    # Al terminar de editar, el cambio se ve marcado dentro del prompt completo.
    pg.click("#pe-editar")
    expect(pg.locator(".pa-bloque.elegido .pa-linea.pone")).to_contain_text("Regla e2e.")
    pg.click("#pe-enviar")
    expect(pg.locator("#pe-estado")).to_contain_text("En revisión")
    expect(pg.locator('#prompts-lista .prompts-item[data-clave="seo"] .prompts-chip')).to_have_text("En revisión")
    expect(pg.locator("#nav-badge-prompts")).to_have_text("1")

    # Aprobar pide confirmación con el diff a la vista; cancelar no activa nada.
    pg.click("#pe-aprobar")
    expect(pg.locator("#pa-diff .diff-linea.pone")).to_contain_text("Regla e2e.")
    pg.click("#pa-no")
    expect(pg.locator("#pe-estado")).to_contain_text("En revisión")
    pg.click("#pe-aprobar")
    pg.click("#pa-si")
    expect(pg.locator("#pe-estado")).to_have_text("Activa · v1")
    expect(pg.locator("#nav-badge-prompts")).to_have_text("")

    # El prompt completo ya la usa, sin marcas, y el original queda en el historial para restaurarlo.
    expect(pg.locator(".pa-bloque.elegido")).to_contain_text("Regla e2e.")
    expect(pg.locator(".pa-bloque.elegido .pa-linea.pone")).to_have_count(0)
    pg.click("#pe-ver-historial")
    pg.click('[data-restaurar="0"]')
    pg.click("#confirmar-si")
    expect(pg.locator("#pe-estado")).to_contain_text("En revisión")
    expect(pg.locator("#pe-aviso")).to_contain_text("texto original")
    pg.click("#pe-aprobar")
    pg.click("#pa-si")
    expect(pg.locator("#pe-estado")).to_have_text("Activa · v2")
    assert "Regla e2e." not in pg.input_value("#pe-texto")


def test_mas_notas_por_dia_en_programacion(pagina):
    pagina.click('.sidebar a[data-seccion="programacion"]')
    pagina.wait_for_function("document.getElementById('hora-generacion').value !== ''")
    expect(pagina.locator(".dia-tarea[data-tipo='generacion']")).to_have_count(1)
    pagina.click("#btn-hora-extra")
    pagina.click("#btn-hora-extra")
    extras = pagina.locator("#horas-extra-generacion input")
    expect(extras).to_have_count(2)
    expect(pagina.locator(".dia-tarea[data-tipo='generacion']")).to_have_count(3)
    expect(pagina.locator("#agenda-dia-resumen")).to_contain_text("También se escriben notas a las")
    expect(pagina.locator("#presupuesto-generacion")).to_contain_text("3 notas")
    barra = pagina.locator("#barra-programacion")
    with pagina.expect_response(lambda r: "/api/generacion-config" in r.url and r.request.method == "POST") as resp:
        barra.locator('[data-accion="guardar"]').click()
    horas = resp.value.request.post_data_json["horas_extra"]
    assert len(horas) == 2
    barra.wait_for(state="hidden")
    pagina.reload()
    pagina.click('.sidebar a[data-seccion="programacion"]')
    expect(pagina.locator("#horas-extra-generacion input")).to_have_count(2)
    # Se sacan (el servidor de los tests es compartido).
    pagina.locator("#horas-extra-generacion .icon-btn").first.click()
    pagina.locator("#horas-extra-generacion .icon-btn").first.click()
    expect(pagina.locator(".dia-tarea[data-tipo='generacion']")).to_have_count(1)
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")


def test_lista_de_temas_en_programacion(pagina, tmp_path):
    """La lista de temas vive en Programación (no en Crear nota) y se guarda con su barra."""
    pagina.click('.sidebar a[data-seccion="crear"]')
    expect(pagina.locator(".fase2-section #f2-temas")).to_have_count(0)
    pagina.click('.sidebar a[data-seccion="programacion"]')
    temas, barra = pagina.locator("#f2-temas"), pagina.locator("#barra-programacion")
    expect(temas).to_be_visible()
    expect(pagina.locator("#f2-temas-estado")).to_have_text("La lista está vacía.")
    temas.fill("- Neumáticos en verano")
    barra.wait_for(state="visible")
    archivo = tmp_path / "temas.txt"
    archivo.write_text("1. Autopartes en Mercado Libre\r\nNeumáticos en verano\r\n", encoding="utf-8")
    pagina.set_input_files("#f2-temas-archivo", str(archivo))
    expect(pagina.locator("#f2-temas-estado")).to_contain_text("La próxima nota usa: Neumáticos en verano")
    with pagina.expect_response(lambda r: "/api/fase2/temas" in r.url and r.request.method == "POST"):
        barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")
    expect(temas).to_have_value("Neumáticos en verano\nAutopartes en Mercado Libre")   # limpia: sin viñetas ni repetidos
    pagina.reload()
    pagina.click('.sidebar a[data-seccion="programacion"]')
    expect(pagina.locator("#f2-temas")).to_have_value("Neumáticos en verano\nAutopartes en Mercado Libre")
    # Salir con la lista sin guardar pide confirmación.
    pagina.locator("#f2-temas").fill("Otro tema")
    pagina.click('.sidebar a[data-seccion="crear"]')
    expect(pagina.locator("#confirmar")).to_be_visible()
    pagina.click("#confirmar-si")   # descarta
    pagina.click('.sidebar a[data-seccion="programacion"]')
    expect(pagina.locator("#f2-temas")).to_have_value("Neumáticos en verano\nAutopartes en Mercado Libre")
    # Se vacía (el servidor de los tests es compartido).
    pagina.locator("#f2-temas").fill("")
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")


def test_rotar_categorias_se_guarda(pagina):
    pagina.click('.sidebar a[data-seccion="crear"]')
    toggle = pagina.locator("#f2-rotar-toggle")
    expect(toggle).to_have_attribute("aria-checked", "false")
    toggle.click()
    expect(toggle).to_have_attribute("aria-checked", "true")
    barra = pagina.locator("#barra-crear")
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")
    pagina.reload()
    pagina.click('.sidebar a[data-seccion="crear"]')
    expect(pagina.locator("#f2-rotar-toggle")).to_have_attribute("aria-checked", "true")
    pagina.locator("#f2-rotar-toggle").click()
    barra.locator('[data-accion="guardar"]').click()
    barra.wait_for(state="hidden")


def test_el_tema_puntual_es_de_un_solo_uso(pagina):
    pedidos = []

    def generar(ruta):
        pedidos.append(ruta.request.post_data_json)
        ruta.fulfill(json={"success": True, "id": "t1", "estado": "pendiente"})
    pagina.route("**/api/corridas/generacion", generar)
    pagina.route("**/api/corridas/t1/log?*", lambda r: r.fulfill(json={
        "success": True, "lineas": ["[OK] Nota generada"], "siguiente": 1, "estado": "ok"}))
    pagina.click('.sidebar a[data-seccion="crear"]')
    pagina.locator("#f2-categorias-grid .toggle-item").first.click()
    pagina.locator("#barra-crear").locator('[data-accion="descartar"]').click()   # no guardar la categoría
    pagina.locator("#f2-categorias-grid .toggle-item").first.click()
    pagina.fill("#f2-tema", "dropshipping en Argentina")
    pagina.fill("#f2-indicaciones", "cerrá con una pregunta")
    pagina.click("#btn-f2-generar")
    expect(pagina.locator("#f2-status")).to_contain_text("correctamente", timeout=10000)
    assert pedidos[0]["tema"] == "dropshipping en Argentina" and pedidos[0]["indicaciones"] == "cerrá con una pregunta"
    expect(pagina.locator("#f2-tema")).to_have_value("")
    expect(pagina.locator("#f2-indicaciones")).to_have_value("")


def test_gasto_de_meses_anteriores_en_el_tablero(pagina):
    pasar_a_dev(pagina)
    pagina.click("#confirmar-si")
    meses = pagina.locator("#g-gasto .gasto-meses li")
    expect(meses).to_have_count(6)
    expect(pagina.locator("#g-gasto .gasto-meses-titulo")).to_have_text("Meses anteriores")


def test_prompts_de_la_ia_en_su_pestana_con_lo_que_cambio_marcado(pagina):
    """Prompts con IA: "Analizar y mejorar ahora" corre en la cola, aplica los cambios en la copia y al
    terminar muestra el prompt de la IA con lo que cambió marcado y qué cambió arriba."""
    seo_ia = "## SEO\n- Título corto.\n- Palabra clave en un subtítulo."
    estado = {"usar": "actuales", "auto": True, "auto_cada": 5, "faltan": 3, "cambiadas": 0, "analisis": None, "mejoras": [],
              "copia": [{"clave": "seo", "titulo": "SEO", "grupo": "base", "cambiada": False, "cambios": 0,
                         "actualizado": None, "desactualizada": False}]}
    mejora = {"id": "m1", "fecha": "2026-11-06T12:00:00Z", "origen": "manual", "resumen": "Pierden puntos por el SEO.",
              "cambios": [{"clave": "seo", "titulo": "SEO", "antes": "x", "despues": seo_ia,
                           "explicacion": "Suma una regla.", "errores": [], "avisos": [], "aplicado": True}]}
    encoladas = []

    def mejorar(r):
        encoladas.append(r.request.post_data_json)
        mejora.update(id="m" + str(len(encoladas)), pedido=r.request.post_data_json.get("pedido", ""))
        estado.update(cambiadas=1, mejoras=[mejora], faltan=5,
                      copia=[{**estado["copia"][0], "cambiada": True, "cambios": 1, "actualizado": mejora["fecha"]}])
        r.fulfill(status=202, json={"success": True, "id": "pia-e2e", "posicion": 0})

    def vista_previa(r):
        cuerpo = r.request.post_data_json or {}
        if cuerpo.get("juego") == "ia" and estado["cambiadas"]:
            r.fulfill(json={"success": True, "persona": "comercial", "prompt": "",
                            "partes": [{"clave": "seo", "titulo": "SEO", "editable": True, "texto": seo_ia}]})
        elif cuerpo.get("juego") in ("ia", "actuales"):
            r.fulfill(json={"success": True, "persona": "comercial", "prompt": "",
                            "partes": [{"clave": "seo", "titulo": "SEO", "editable": True, "texto": "## SEO\n- Título corto."}]})
        else:
            r.continue_()
    pagina.route("**/api/prompts-ia", lambda r: r.fulfill(json={"success": True, **estado}) if r.request.method == "GET" else r.continue_())
    pagina.route("**/api/prompts-ia/mejorar", mejorar)
    pagina.route("**/api/prompts/vista-previa", vista_previa)
    pagina.route("**/api/corridas/pia-e2e/log?*", lambda r: r.fulfill(json={
        "lineas": ["[PROMPTS IA] Analizando las calificaciones de las últimas notas...", "[OK] Copia de la IA mejorada: SEO."],
        "siguiente": 2, "estado": "ok"}))

    pagina.click('.nav-link[data-seccion="prompts"]')
    expect(pagina.locator('#pv-actuales .pv-uso')).to_be_visible()             # en uso, los actuales
    pagina.click("#pv-ia")
    expect(pagina.locator("#pia-vista")).to_be_visible()
    expect(pagina.locator("#prompts-actuales")).to_be_hidden()
    expect(pagina.locator("#pia-estado")).to_contain_text("la próxima, en 3 notas")
    expect(pagina.locator('#pia-lista .prompts-item[data-clave="seo"]')).to_contain_text("Igual")
    pagina.click("#pia-mejorar")
    expect(pagina.locator("#pia-resultado")).to_contain_text("La IA cambió 1 pieza de la copia")
    expect(pagina.locator("#pia-resultado")).to_contain_text("Suma una regla.")
    bloque = pagina.locator('#pia-archivo .pa-bloque[data-clave="seo"]')
    expect(bloque).to_have_class(re.compile("pia-cambiada"))                  # marcada, con el texto limpio
    expect(bloque).to_contain_text("Palabra clave en un subtítulo.")
    expect(bloque.locator(".pa-linea.pone")).to_have_count(0)
    # Las diferencias se ven en el Historial, como en los actuales.
    pagina.click("#pia-ver-historial")
    expect(pagina.locator("#pia-archivo")).to_be_hidden()
    cambio = pagina.locator("#pia-historial .pia-cambio").first
    cambio.locator("summary").click()
    expect(cambio.locator(".diff-linea.pone").last).to_contain_text("Palabra clave en un subtítulo.")
    pagina.click("#pia-ver-historial")
    expect(pagina.locator("#pia-archivo")).to_be_visible()
    expect(pagina.locator('#pia-lista .prompts-item[data-clave="seo"]')).to_contain_text("✦ 1")
    assert encoladas == [{}]
    # Tocar una pieza la marca en la lista y en el prompt.
    pagina.click('#pia-lista .prompts-item[data-clave="seo"]')
    expect(pagina.locator('#pia-lista .prompts-item[data-clave="seo"]')).to_have_class(re.compile("activo"))
    expect(bloque).to_have_class(re.compile("pia-elegida"))
    # El pedido a mano también va a la cola: enviar se habilita al escribir (o con una sugerencia).
    # La pieza del pedido se elige en una lista propia.
    pagina.click("#pia-pieza-btn")
    pagina.locator('#pia-pieza-menu [role="option"][data-clave="seo"]').click()
    expect(pagina.locator("#pia-pieza-btn")).to_contain_text("SEO")
    expect(pagina.locator("#pia-pieza-menu")).to_be_hidden()
    expect(pagina.locator("#pia-pedir")).to_be_disabled()
    pagina.locator(".pia-sugerencia", has_text="Que use voseo en toda la nota").click()
    expect(pagina.locator("#pia-pedido")).to_have_value("Que use voseo en toda la nota")
    pagina.click("#pia-pedir")
    expect(pagina.locator("#pia-pedido")).to_have_value("")
    assert encoladas[-1] == {"pedido": "Que use voseo en toda la nota", "claves": ["seo"]}


def test_prompts_de_la_ia_se_usan_y_la_mejora_automatica_se_apaga(pagina):
    # La activación necesita una copia ya probada. La comparación del backend
    # se ejercita con proveedor simulado en test_prompts_evaluacion.
    estado = pagina.evaluate("async () => (await fetch('/api/prompts-ia')).json()")
    estado.update(validada=True, aviso="")
    pagina.route("**/api/prompts-ia", lambda r: r.fulfill(json=estado))
    def usar(r):
        estado["usar"] = r.request.post_data_json["usar"]
        r.fulfill(json=estado)
    def auto(r):
        estado["auto"] = r.request.post_data_json["auto"]
        r.fulfill(json=estado)
    pagina.route("**/api/prompts-ia/usar", usar)
    pagina.route("**/api/prompts-ia/auto", auto)
    pagina.click('.nav-link[data-seccion="prompts"]')
    pagina.click("#pv-ia")
    pagina.get_by_role("button", name="Usar estos prompts").click()
    expect(pagina.locator('#pv-ia .pv-uso')).to_be_visible()
    expect(pagina.locator("#pia-uso-estado")).to_contain_text("En uso")
    pagina.click("#pv-actuales")
    expect(pagina.locator("#pv-aviso")).to_be_visible()                          # avisa que se usan los de la IA
    pagina.click("#pv-volver")
    expect(pagina.locator('#pv-actuales .pv-uso')).to_be_visible()
    expect(pagina.locator("#pv-aviso")).to_be_hidden()
    pagina.click("#pv-ia")
    pagina.click("#pia-auto")
    expect(pagina.locator("#pia-auto")).to_have_attribute("aria-checked", "false")
    expect(pagina.locator("#pia-auto-estado")).to_have_text("Apagada")
    pagina.click("#pia-auto")
    expect(pagina.locator("#pia-auto")).to_have_attribute("aria-checked", "true")


def test_imagenes_se_pueden_ver_y_elegir_para_un_pedido(pagina):
    pagina.click('.nav-link[data-seccion="prompts"]')
    pagina.click('#prompts-lista [data-clave="imagenes"]')
    expect(pagina.locator('#pe-archivo-cuerpo')).to_contain_text(
        "Imágenes: selección y portada")
    pagina.click("#pv-ia")
    pagina.click('#pia-lista [data-clave="imagenes"]')
    expect(pagina.locator('#pia-archivo .pa-bloque[data-clave="imagenes"]')).to_contain_text(
        "Para la portada elegí una foto sin personas.")
    pagina.click("#pia-pieza-btn")
    pagina.locator('#pia-pieza-menu [role="option"][data-clave="imagenes"]').click()
    expect(pagina.locator("#pia-pieza-btn")).to_contain_text("Imágenes")
    expect(pagina.locator("#pia-pieza")).to_have_value("imagenes")


@pytest.mark.parametrize("parcial", [False, True])
def test_un_pedido_fallido_no_muestra_exito_anterior_ni_borra_el_pedido(pagina, parcial):
    cambio = {"clave": "seo", "titulo": "SEO", "antes": "## SEO\nAntes.", "despues": "## SEO\nDespués.",
              "explicacion": "Título corto.", "aplicado": True, "errores": [], "avisos": []}
    vieja = {"id": "anterior", "origen": "pedido", "pedido": "Un pedido anterior", "cambios": [cambio]}
    estado = pagina.evaluate("async () => (await fetch('/api/prompts-ia')).json()")
    estado.update(usar="actuales", mejoras=[vieja])
    pedido = "Acortá el título y cambiá las imágenes"

    def mejorar(r):
        if parcial:
            nueva = {"id": "nueva", "origen": "pedido", "pedido": pedido, "cambios": [cambio],
                     "error": "El pedido se aplicó parcialmente: Imágenes no pasó la validación."}
            # Otra mejora aparece antes: se muestra la identificada por el trabajo, no la primera.
            estado["mejoras"] = [vieja, nueva]
        r.fulfill(status=202, json={"success": True, "id": "pedido-fallido", "posicion": 0})

    pagina.route("**/api/prompts-ia", lambda r: r.fulfill(json=estado))
    pagina.route("**/api/prompts-ia/mejorar", mejorar)
    pagina.route("**/api/corridas/pedido-fallido/log?*", lambda r: r.fulfill(json={
        "lineas": ["[PROMPTS IA RESULTADO] nueva"] if parcial else ["[ERROR] La IA no está disponible."],
        "siguiente": 1, "estado": "error", "error": "La IA no está disponible."}))
    pagina.click('.nav-link[data-seccion="prompts"]')
    pagina.click("#pv-ia")
    pagina.fill("#pia-pedido", pedido)
    pagina.click("#pia-pedir")
    expect(pagina.locator("#pia-resultado")).to_contain_text("parcialmente" if parcial else "no cambió nada")
    expect(pagina.locator("#pia-resultado")).to_have_class(re.compile("sin-cambios"))
    expect(pagina.locator("#pia-pedido")).to_have_value(pedido)
    if parcial:
        expect(pagina.locator("#pia-resultado")).to_contain_text("Usar estos prompts")
    else:
        expect(pagina.locator("#pia-resultado")).not_to_contain_text("La IA cambió")


def test_propuesta_que_baja_de_ocho_a_seis_muestra_comparacion_y_no_se_activa(pagina):
    estado = pagina.evaluate("async () => (await fetch('/api/prompts-ia')).json()")
    estado.update(usar="actuales", validada=False, mejoras=[])
    pedido = "Mejorá la redacción de los títulos"
    evaluacion = {"estado": "rechazada", "antes": 8, "despues": 6,
                  "motivo": "La propuesta baja una calificación.", "casos": [
                      {"persona": "comercial", "antes": {"puntaje": 8}, "despues": {"puntaje": 6}}
                      for _ in range(3)]}
    def mejorar(r):
        estado["mejoras"] = [{"id": "comparacion", "origen": "pedido", "pedido": pedido, "cambios": [],
                             "error": "Se conservan los prompts anteriores.", "evaluacion": evaluacion}]
        r.fulfill(status=202, json={"success": True, "id": "prueba-calidad", "posicion": 0})
    pagina.route("**/api/prompts-ia", lambda r: r.fulfill(json=estado))
    pagina.route("**/api/prompts-ia/mejorar", mejorar)
    pagina.route("**/api/corridas/prueba-calidad/log?*", lambda r: r.fulfill(json={
        "lineas": ["[PROMPTS IA RESULTADO] comparacion"], "siguiente": 1, "estado": "error"}))
    pagina.click('.nav-link[data-seccion="prompts"]')
    pagina.click("#pv-ia")
    expect(pagina.locator("#pia-usar")).to_be_disabled()
    pagina.fill("#pia-pedido", pedido)
    pagina.click("#pia-pedir")
    expect(pagina.locator("#pia-resultado")).to_contain_text("8/10 → 6/10")
    expect(pagina.locator("#pia-resultado")).to_contain_text("3 casos comparados")
    expect(pagina.locator("#pia-pedido")).to_have_value(pedido)
    expect(pagina.locator("#pia-usar")).to_be_disabled()
    expect(pagina.locator("#pia-uso-estado")).to_contain_text("Sin usar")


def test_carpeta_de_cliente_guarda_datos_y_eventos(pagina):
    pagina.click('.sidebar a[data-seccion="clientes"]')
    expect(pagina.locator("#dato-titulo")).to_be_disabled()   # sin cliente elegido no se carga nada
    pagina.fill("#carpeta-buscar", "zzz")
    expect(pagina.locator("#carpeta-lista")).to_contain_text("Ningún cliente coincide.")
    pagina.fill("#carpeta-buscar", "acm")
    pagina.click('#carpeta-lista button[data-slug="acme"]')
    expect(pagina.locator("#carpeta-nombre")).to_have_text("ACME Autopartes")
    expect(pagina.locator("#dato-titulo")).to_be_enabled()
    pagina.click("#carpeta-agregar-datos summary")

    pagina.fill("#dato-titulo", "Contacto comercial")
    pagina.fill("#dato-contenido", "Ana Gómez, gerenta de compras")
    pagina.click("#carpeta-form-dato button[type=submit]")
    fila = pagina.locator("#carpeta-datos .carpeta-fila", has_text="Contacto comercial")
    expect(fila).to_contain_text("Ana Gómez, gerenta de compras")
    expect(pagina.locator("#carpeta-fb-datos")).to_have_text("Guardado.")

    fila.locator(".carpeta-elegir").check()
    expect(pagina.locator("#carpeta-elegidas")).to_have_text("1")
    pagina.click("#carpeta-tab-eventos")
    pagina.click("#carpeta-agregar-eventos summary")
    pagina.fill("#evento-nombre", "Lanzamiento en Automechanika")
    pagina.fill("#evento-fecha", "2026-12-03")
    pagina.fill("#evento-lugar", "Buenos Aires")
    pagina.click("#carpeta-form-evento button[type=submit]")
    evento = pagina.locator("#carpeta-eventos .carpeta-fila", has_text="Lanzamiento en Automechanika")
    expect(evento).to_contain_text("Buenos Aires")
    expect(pagina.locator("#carpeta-fb-eventos")).to_have_text("Guardado.")
    expect(pagina.locator("#carpeta-n-eventos")).to_have_text("1")

    evento.locator(".icon-btn").click()
    pagina.click("#confirmar-si")
    evento.wait_for(state="detached")
    expect(pagina.locator("#carpeta-n-eventos")).to_have_text("0")

    # En portugués se traduce la interfaz, no lo que se cargó.
    elegir_idioma(pagina, "pt")
    expect(pagina.locator("#carpetas-title")).to_have_text("Pastas de clientes")
    pagina.click("#carpeta-tab-datos")
    expect(fila).to_contain_text("Contacto comercial")
