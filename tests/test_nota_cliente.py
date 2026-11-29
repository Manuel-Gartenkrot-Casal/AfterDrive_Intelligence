"""Tests de la nota de cliente (nota_cliente.py): sin noticias, solo carpeta y web, y el juez en bucle."""

import mongomock
import pytest

from afterdrive.generacion import contexto_noticias, nota_cliente
from afterdrive.generacion import generar_nota_fase2 as g
from afterdrive.generacion.contexto_noticias import Noticia
from afterdrive.ia import redaccion
from tests.test_generacion import entorno, notas_en_espanol  # noqa: F401  (fixtures)

WEB = "https://autonautica.example.com"
ENTRADAS = [
    {"id": "a" * 24, "tipo": "dato", "titulo": "Resultados", "contenido": "Pasó de 30 a 400 pedidos mensuales."},
    {"id": "b" * 24, "tipo": "evento", "nombre": "Expo Bahía", "fecha": "2026-05-10", "lugar": "Bahía Blanca",
     "descripcion": "Presentación del catálogo."},
]
PASA = {"pasa": True, "confianza": 0.9, "calificacion": 5, "etiquetas": [], "comentario": "bien", "motivos": [],
        "alephee": {}, "modelo": "evaluacion"}
NO_PASA = {**PASA, "pasa": False, "calificacion": 2, "motivos": ["sacá la frase de folleto del segundo párrafo"]}


@pytest.fixture
def cliente(entorno, monkeypatch):  # noqa: F811
    col = mongomock.MongoClient().db.clientes
    col.insert_one({"slug": "autonautica", "nombre": "Autonáutica", "url": WEB, "modo": "mencionar"})
    monkeypatch.setattr(g, "col_clientes", col)

    def sin_noticias(*a, **k):
        raise AssertionError("una nota de cliente no busca noticias")
    monkeypatch.setattr(contexto_noticias, "seleccionar", sin_noticias)
    monkeypatch.setattr(contexto_noticias, "seleccionar_archivo", sin_noticias)
    monkeypatch.setattr(g.notas_blog, "relacionadas", sin_noticias)
    monkeypatch.setattr(nota_cliente.carpetas, "listar", lambda slug, tipo=None, col=None: [dict(e) for e in ENTRADAS])
    monkeypatch.setattr(nota_cliente, "leer_web", lambda url: Noticia(
        id=None, titulo="Autonáutica | Distribuidor", cuerpo="56 años en el mercado argentino.", url=url,
        fuente="Web del cliente", imagen_buscada=True))
    return entorno


def _juicios(monkeypatch, *seguidos):
    cola = list(seguidos)
    llamadas = []

    def juzgar(*a, **k):
        llamadas.append(k)
        return dict(cola.pop(0) if len(cola) > 1 else cola[0])
    monkeypatch.setattr(g.juez, "juzgar", juzgar)
    return llamadas


def test_sale_solo_de_las_entradas_elegidas_y_la_web(cliente, monkeypatch):
    llamadas, col, usadas = cliente
    _juicios(monkeypatch, PASA)
    r = g.generar_nota(["casos-de-exito"], cliente_solo="autonautica", entradas=["a" * 24])
    assert r["success"], r
    doc = col.docs[0]
    assert doc["pipeline"] == "cliente"
    assert doc["nota_cliente"]["entradas"] == ["a" * 24]
    assert "30 a 400 pedidos" in llamadas["user"] and WEB in llamadas["user"]
    assert "Expo Bahía" not in llamadas["user"]          # el evento no se eligió
    assert [f["url"] for f in doc["fuentes"]] == [WEB]   # Fuentes: solo la web
    assert doc["contenido"].count("](") >= 1 and "https://n/" not in doc["contenido"]
    assert usadas == []                                  # no marca noticias como usadas
    assert "Autonáutica" in llamadas["system"] and "No nombres ninguna empresa" in llamadas["system"]


def test_el_juez_hace_corregir_hasta_que_pasa(cliente, monkeypatch):
    llamadas, col, _ = cliente
    jueces = _juicios(monkeypatch, NO_PASA, NO_PASA, PASA)
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    doc = col.docs[0]
    assert doc["calidad"]["rondas_juez"] == 2
    assert doc["juicio"]["pasa"] is True
    assert all(k.get("estricto") and "mucho más exigente" in k.get("extra_system", "") for k in jueces)


def test_si_nunca_pasa_se_guarda_la_mejor_sin_aprobar_tras_4_rondas(cliente, monkeypatch):
    llamadas, col, _ = cliente
    jueces = _juicios(monkeypatch, NO_PASA)
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    doc = col.docs[0]
    assert doc["calidad"]["rondas_juez"] == nota_cliente.MAX_RONDAS == 4
    assert len(jueces) == 5                       # el primero y uno por ronda
    assert doc["juicio"]["pasa"] is False
    assert not g.juez.decidir(doc)["pasa"]        # no se aprueba sola


def test_cliente_sin_informacion_no_genera(cliente, monkeypatch):
    monkeypatch.setattr(nota_cliente.carpetas, "listar", lambda slug, tipo=None, col=None: [])
    monkeypatch.setattr(nota_cliente, "leer_web", lambda url: None)
    r = g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")
    assert not r["success"] and "No hay información" in r["error"]


def test_calificacion_3_no_pasa_aunque_el_juez_diga_que_si(monkeypatch):
    monkeypatch.setattr(g.juez.llm, "disponible", lambda: True)
    monkeypatch.setattr(g.juez.llm, "completar", lambda *a, **k: '{"pasa": true, "confianza": 0.9, "calificacion": 3}')
    j = nota_cliente.juzgar("# Nota", "info", {"nombre": "X"}, ["casos-de-exito"])
    assert j["pasa"] is False and j["motivos"]


def test_todas_las_personas_son_comerciales_con_su_tono():
    for slug in redaccion.PERSONAS:
        p = redaccion.persona(slug, piezas=nota_cliente.piezas(slug, ["casos-de-exito"]))
        assert p["rol"] == redaccion.PERSONAS["comercial"]["rol"]
        assert nota_cliente.TONOS[slug] in p["estilo"]
        assert "no repita cifras" in p["estructura"][-1]


def test_otra_categoria_no_usa_la_estructura_de_caso():
    p = redaccion.persona("comercial", piezas=nota_cliente.piezas("comercial", ["eventos"]))
    assert not any("cliente de Alephee" in e for e in p["estructura"])


def test_api_caso_de_exito_sin_cliente_da_400(monkeypatch):
    from afterdrive import db, flask_api
    col = mongomock.MongoClient().db.clientes
    col.insert_one({"slug": "autonautica", "nombre": "Autonáutica"})
    monkeypatch.setattr(db, "col_clientes", col)
    with flask_api.app.app_context():
        _, error = flask_api._argv_generar({"categorias": ["casos-de-exito"]})
        assert error[1] == 400
        argv, error = flask_api._argv_generar({"categorias": ["casos-de-exito"], "cliente_solo": "autonautica",
                                               "entradas": ["a" * 24]})
        assert error is None
        assert argv[:3] == ["--cliente-solo=autonautica", "--entradas", "a" * 24]
        _, error = flask_api._argv_generar({"categorias": ["eventos"], "cliente_solo": "no-existe"})
        assert error[1] == 404


def test_caso_de_exito_sin_implicancias_ni_faq(cliente, monkeypatch):
    llamadas, col, _ = cliente
    _juicios(monkeypatch, PASA)
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    assert "Sin secciones de implicancias ni de preguntas frecuentes" in llamadas["system"]
    assert "Secciones fijas al final" not in llamadas["system"]
    sin = "# Título\n\n## Algo\nTexto del caso.\n\n*Meta.*"
    voz = redaccion.voz_de_idioma("es")
    codigos = lambda r: {h.codigo for h in r.hallazgos}   # noqa: E731
    assert "sin_implicancias" in codigos(g.calidad.revisar(sin, voz))
    assert "sin_implicancias" not in codigos(g.calidad.revisar(sin, voz, faq=False, implicancias=False))


def test_otra_categoria_de_cliente_mantiene_las_secciones_fijas(cliente, monkeypatch):
    llamadas, col, _ = cliente
    _juicios(monkeypatch, PASA)
    assert g.generar_nota(["eventos"], cliente_solo="autonautica")["success"]
    assert "Secciones fijas al final" in llamadas["system"]


def test_la_informacion_del_cliente_llega_completa(capsys):
    def fuentes(*largos, **extra):
        return [Noticia(id=None, titulo=f"t{i}", cuerpo="a" * (largo - 3) + "FIN", **extra) for i, largo in enumerate(largos)]
    texto = contexto_noticias.formatear(fuentes(8000, *[1500] * 13, entera=True))
    assert texto.count("FIN") == 14 and "[AVISO]" not in capsys.readouterr().out
    # Pasado el tope, las cortas siguen enteras, la larga se recorta y se avisa.
    texto = contexto_noticias.formatear(fuentes(60000, 1000, entera=True))
    assert texto.count("FIN") == 1 and len(texto) > 38000 and "recortada" in capsys.readouterr().out
    # Las noticias siguen repartiendo el presupuesto de siempre.
    assert len(contexto_noticias.formatear(fuentes(8000, 8000))) < 7500


def test_el_juez_de_cliente_ve_todo_el_contexto(monkeypatch):
    visto = {}
    monkeypatch.setattr(g.juez.llm, "disponible", lambda: True)
    monkeypatch.setattr(g.juez.llm, "completar",
                        lambda *a, **k: visto.update(pedido=str((a, k))) or '{"pasa": true, "calificacion": 5}')
    nota_cliente.juzgar("# Nota", "x" * 30000 + "FINAL", {"nombre": "X"}, ["casos-de-exito"])
    assert "FINAL" in visto["pedido"]


def test_lee_las_secciones_principales_del_mismo_sitio(monkeypatch):
    from afterdrive.ingesta import imagen_articulo, scraper
    paginas = {
        "https://www.acme.com/": '<title>Acme</title><nav><a href="/nosotros">Nosotros</a></nav>'
                                 '<a href="/s">Servicios</a><a href="/contacto">Contacto</a>'
                                 '<a href="https://otro.com/nosotros">Nosotros</a><p>Portada</p><div>80 años</div>',
        "https://www.acme.com/nosotros": "<p>29.000 artículos</p>",
        "https://www.acme.com/s": "<p>Catálogo online</p>",
    }
    pedidas = []
    monkeypatch.setattr(scraper, "url_publica", lambda u: True)
    monkeypatch.setattr(scraper, "descargar", lambda u: pedidas.append(u) or paginas.get(u))
    monkeypatch.setattr(nota_cliente, "_bajar_subpagina", lambda u, sitio: pedidas.append(u) or paginas.get(u))
    monkeypatch.setattr(imagen_articulo, "extraer_todas", lambda html, u: [])
    monkeypatch.setattr(nota_cliente, "fotos_renderizadas", lambda u: [])
    web = nota_cliente.leer_web("https://www.acme.com/")
    assert pedidas == list(paginas)
    assert all(t in web.cuerpo for t in ("Portada", "80 años", "29.000 artículos", "Catálogo online"))
    assert web.url == "https://www.acme.com/" and web.entera


def test_portada_larga_y_pagina_caida_no_pierden_el_resto(monkeypatch):
    from afterdrive.ingesta import imagen_articulo, scraper
    monkeypatch.setattr(scraper, "url_publica", lambda u: True)
    monkeypatch.setattr(scraper, "descargar", lambda u: '<a href="/nosotros">N</a><a href="/servicios">S</a>'
                                                        "<p>" + "a" * 50000 + "</p>")
    monkeypatch.setattr(nota_cliente, "_bajar_subpagina",
                        lambda u, s: "<p>Somos ACME</p>" if u.endswith("nosotros") else None)
    monkeypatch.setattr(imagen_articulo, "extraer_todas", lambda html, u: [])
    monkeypatch.setattr(nota_cliente, "fotos_renderizadas", lambda u: [])
    web = nota_cliente.leer_web("https://acme.com/")
    assert "Somos ACME" in web.cuerpo and len(web.cuerpo) <= nota_cliente.WEB_MAX + 10


def test_subpagina_que_redirige_afuera_no_se_lee(monkeypatch):
    import requests

    from afterdrive.ingesta import scraper
    pedidas = []

    class Respuesta:
        is_redirect, headers = True, {"location": "http://169.254.169.254/latest"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(scraper, "url_publica", lambda u: True)
    monkeypatch.setattr(requests, "get", lambda u, **k: pedidas.append(u) or Respuesta())
    assert nota_cliente._bajar_subpagina("https://acme.com/nosotros", "acme.com") is None
    assert pedidas == ["https://acme.com/nosotros"]


def test_modo_compacto_y_verificacion_de_cifras(monkeypatch):
    from afterdrive.generacion import verificacion
    from afterdrive.ia import llm
    larga = [Noticia(id=None, titulo="t", cuerpo="dato. " * 2000 + "Son 45 depósitos.", entera=True)]
    assert len(contexto_noticias.formatear(larga, max_chars=3500, completa=False)) < 3700
    visto = []
    monkeypatch.setattr(llm, "completar", lambda s, u, **k: visto.append(u) or '{"datos": []}')
    verificacion._preguntar_al_modelo(["45"], larga, "")
    assert "45 depósitos" in visto[0]


def test_el_caso_no_hereda_lo_de_las_notas_de_noticias(cliente, monkeypatch):
    llamadas, col, _ = cliente
    jueces = _juicios(monkeypatch, PASA)
    cal = g._calibracion("comercial")
    cal.reglas, cal.aciertos = ["Dejá algo accionable para un distribuidor."], ["Buen ángulo de mercado."]
    monkeypatch.setattr(g, "_calibracion", lambda persona: cal)
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    todo = llamadas["system"] + llamadas["user"]
    assert "accionable para un distribuidor" not in todo and "Buen ángulo de mercado" not in todo
    assert "dos primeros párrafos que Autonáutica es cliente de Alephee" in llamadas["system"]
    assert "https://alephee.com/form-hubspot?lang=" in llamadas["system"]
    assert jueces


def test_el_caso_no_se_planifica_como_noticia(cliente, monkeypatch):
    llamadas, col, _ = cliente
    _juicios(monkeypatch, PASA)
    monkeypatch.setattr(g.plan, "planificar", lambda *a, **k: pytest.fail("un caso no usa el plan de noticias"))
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    assert "como máximo la de" in llamadas["system"] and "Plan de la nota" not in llamadas["user"]


def test_el_formulario_de_reunion_cambia_de_idioma_al_traducir(monkeypatch):
    from afterdrive import traducciones
    from afterdrive.ia import llm
    nota = "# Título\n\n[Agendá](https://alephee.com/form-hubspot?lang=pt)"
    monkeypatch.setattr(llm, "completar", lambda *a, **k: nota)
    assert "form-hubspot?lang=en" in traducciones.traducir(nota, "pt", "en")


def test_fotos_de_la_web_renderizada_grandes_y_a_mayor_tamano():
    halladas = [
        {"url": "https://www.acme.com/images/col/47?dpr=2&fit=crop&h=711&w=400", "alt": " Salón ", "w": 400, "h": 710},
        {"url": "https://www.acme.com/images/col/47?w=700", "w": 700, "h": 500},        # la misma, otro tamaño
        {"url": "https://www.acme.com/images/logo_image?v=1", "w": 2190, "h": 404},     # logo
        {"url": "https://www.acme.com/images/thumb/1?w=60", "w": 60, "h": 60},          # miniatura
        {"url": "https://www.acme.com/images/franja/105", "w": 1400, "h": 205},         # franja
        {"url": "http://www.acme.com/insegura.jpg", "w": 900, "h": 600},                # sin https
        {"url": "https://cdn.acme.com/deposito.jpg", "w": 1200, "h": 800},
    ]
    fotos = nota_cliente._filtrar_fotos(halladas, 10)
    assert [f["url"] for f in fotos] == [
        "https://www.acme.com/images/col/47?dpr=1&fit=crop&h=675&w=1200",   # recortada apaisada, dpr 2 → 1
        "https://cdn.acme.com/deposito.jpg"]
    assert fotos[0]["alt"] == "Salón"


def test_leer_web_usa_el_navegador_solo_si_faltan_fotos(monkeypatch):
    from afterdrive.ingesta import imagen_articulo, scraper
    monkeypatch.setattr(scraper, "url_publica", lambda u: True)
    monkeypatch.setattr(scraper, "descargar", lambda u: "<title>Acme</title><p>Hola</p>")
    abiertas = []
    monkeypatch.setattr(nota_cliente, "fotos_renderizadas",
                        lambda u: abiertas.append(u) or [{"url": "https://acme.com/a.jpg", "alt": ""}])
    monkeypatch.setattr(imagen_articulo, "extraer_todas", lambda html, u: [])
    web = nota_cliente.leer_web("https://acme.com/")
    assert abiertas == ["https://acme.com/"] and web.imagen["url"] == "https://acme.com/a.jpg"
    tres = [{"url": f"https://acme.com/{i}.jpg", "alt": ""} for i in range(3)]
    monkeypatch.setattr(imagen_articulo, "extraer_todas", lambda html, u: tres)
    assert nota_cliente.leer_web("https://acme.com/").imagenes == tres and len(abiertas) == 1


def test_los_links_a_fotos_de_la_carpeta_son_fotos_del_cliente():
    texto = ("Link a fotos\nhttps://acme.com/fotos/deposito.JPG y "
             "https://drive.google.com/file/d/1AbCdEfGhIjKlMnOpQrStUvWx/view?usp=sharing, "
             "https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOpQrStUvWx (carpeta) https://acme.com/nosotros")
    assert [f["url"] for f in nota_cliente.fotos_de_texto(texto)] == [
        "https://acme.com/fotos/deposito.JPG",
        "https://drive.google.com/thumbnail?id=1AbCdEfGhIjKlMnOpQrStUvWx&sz=w1600"]
    n = nota_cliente._de_entrada({"tipo": "dato", "titulo": "Formulario: Fotos y logo", "contenido": texto})
    web = Noticia(id=None, titulo="Web", cuerpo="", url=WEB, fuente="Web del cliente",
                  imagen={"url": "https://w/1.jpg", "alt": ""}, imagenes=[{"url": "https://w/1.jpg", "alt": ""}])
    assert nota_cliente.para_fotos([web, n])[0] is n


def test_nota_de_cliente_solo_con_fotos_del_cliente(cliente, monkeypatch):
    llamadas, col, _ = cliente
    _juicios(monkeypatch, PASA)
    from afterdrive.generacion import imagen_destacada
    pedidos = []
    monkeypatch.setattr(imagen_destacada, "elegir", lambda ns, titulo, **k: pedidos.append(k) or
                        imagen_destacada.Eleccion([], "ia", {}, motivo="La IA descartó todas las fotos."))
    monkeypatch.setattr(g.imagenes_respaldo, "buscador", lambda *a, **k: pytest.fail("sin bancos de imágenes"))
    assert g.generar_nota(["casos-de-exito"], cliente_solo="autonautica")["success"]
    assert pedidos == [{"criterios_extra": nota_cliente.CRITERIOS_FOTOS, "ultimo_recurso": False}]
    assert "imagen" not in col.docs[0]


def test_sin_ultimo_recurso_la_nota_queda_sin_foto(monkeypatch):
    from afterdrive.generacion import imagen_destacada
    n = Noticia(id=None, titulo="Web", cuerpo="", url=WEB, fuente="Web del cliente", imagen_buscada=True,
                imagen={"url": "https://w/1.jpg", "alt": ""}, imagenes=[{"url": "https://w/1.jpg", "alt": ""}])
    criterios = []

    def ronda(cands, titulo, angulo, cantidad, portada=False, criterios_extra=""):
        criterios.append(criterios_extra)
        return imagen_destacada.Eleccion([], "ia", {"https://w/1.jpg": {"apta": False, "motivo": "Es un banner."}})
    monkeypatch.setattr(imagen_destacada, "_ronda", ronda)
    monkeypatch.setattr(imagen_destacada, "_cualquiera_bajable", lambda *a: pytest.fail("sin último recurso"))
    e = imagen_destacada.elegir([n], "Caso", criterios_extra="SOLO DEL CLIENTE", ultimo_recurso=False)
    assert e.imagenes == [] and criterios and set(criterios) == {"SOLO DEL CLIENTE"}


def test_fotos_distintas_en_la_misma_ruta_y_urls_firmadas():
    halladas = [{"url": f"https://acme.com/_next/image?url=%2Ff{i}.jpg&w=640", "w": 640, "h": 480} for i in range(3)]
    halladas.append({"url": "https://img.acme.com/x.jpg?w=400&s=abc123", "w": 400, "h": 300})
    fotos = nota_cliente._filtrar_fotos(halladas, 10)
    assert len(fotos) == 4 and fotos[-1]["url"] == "https://img.acme.com/x.jpg?w=400&s=abc123"


def test_link_a_foto_al_final_de_una_frase():
    fotos = nota_cliente.fotos_de_texto("Están en https://acme.com/a.jpg, y https://acme.com/b.png.")
    assert [f["url"] for f in fotos] == ["https://acme.com/a.jpg", "https://acme.com/b.png"]


def test_foto_pesada_llega_achicada_a_la_ia():
    import io

    from PIL import Image

    from afterdrive.generacion import imagen_destacada
    crudo = io.BytesIO()
    Image.effect_noise((3000, 3000), 100).convert("RGB").save(crudo, "PNG")
    assert len(crudo.getvalue()) > imagen_destacada.MAX_BYTES_IA
    achicada, mime = imagen_destacada._para_la_ia(crudo.getvalue(), "image/png")
    assert mime == "image/jpeg" and len(achicada) <= imagen_destacada.MAX_BYTES_IA
    assert Image.open(io.BytesIO(achicada)).size == (2000, 2000)


def test_las_fotos_verticales_se_recortan_apaisadas_o_se_descartan():
    halladas = [
        {"url": "https://acme.com/recorta.jpg?fit=crop&w=400&h=710", "w": 400, "h": 710},
        {"url": "https://acme.com/vertical.jpg?w=400", "w": 400, "h": 710},
        {"url": "https://acme.com/vertical-firmada.jpg?w=400&s=x", "w": 400, "h": 710},
        {"url": "https://acme.com/apaisada.jpg?w=600&h=400", "w": 600, "h": 400},
        {"url": "https://acme.com/franja.jpg?fit=crop&w=1400&h=350", "w": 1400, "h": 350},   # banner: se descarta
    ]
    assert [f["url"] for f in nota_cliente._filtrar_fotos(halladas, 10)] == [
        "https://acme.com/recorta.jpg?fit=crop&w=1200&h=675",
        "https://acme.com/apaisada.jpg?w=1200&h=800"]


def test_las_fotos_de_tienda_nube_se_piden_grandes():
    base = "https://acdn-us.mitiendanube.com/stores/006/859/125/products/7937199-1-6126"
    assert nota_cliente._grande_tiendanube(base + "-480-0.webp") == base + "-1024-1024.webp"
    assert nota_cliente._grande_tiendanube("https://acme.com/foto-480-0.webp") == "https://acme.com/foto-480-0.webp"
