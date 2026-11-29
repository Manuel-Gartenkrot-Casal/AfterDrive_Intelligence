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
        assert "un párrafo corto por cada dato relevante" in p["estructura"][-1]


def test_otra_categoria_no_usa_la_estructura_de_caso():
    p = redaccion.persona("comercial", piezas=nota_cliente.piezas("comercial", ["eventos"]))
    assert not any("cada dato relevante" in e for e in p["estructura"])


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
