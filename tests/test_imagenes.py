"""Tests de la imagen destacada: la foto del artículo scrapeado, elegida para la nota y copiada a HubSpot."""

import json

import mongomock
import pytest
from bson import ObjectId

from afterdrive import historial, hubspot, imagen_web
from afterdrive.generacion import contexto_noticias, imagen_destacada
from afterdrive.generacion.contexto_noticias import Noticia
from afterdrive.ingesta import imagen_articulo

# Capturada al importar, antes de que conftest la reemplace para que los tests no descarguen páginas.
_BUSCAR_IMAGEN = contexto_noticias._buscar_imagen
_BAJABLES = imagen_destacada._bajables   # idem con la comprobación de que las fotos se puedan bajar
JPG = b"\xff\xd8\xff\xe0falso"


# ── Extracción desde el HTML ──────────────────────────────────────────────────


def _html(cabeza="", cuerpo=""):
    return f"<html><head>{cabeza}</head><body>{cuerpo}</body></html>"


def test_toma_og_image_con_su_alt():
    html = _html('<meta property="og:image" content="https://cdn.sitio.com/fotos/frenos.jpg">'
                 '<meta property="og:image:alt" content="Pastillas de freno">')
    assert imagen_articulo.extraer(html, "https://sitio.com/nota") == {
        "url": "https://cdn.sitio.com/fotos/frenos.jpg", "alt": "Pastillas de freno"}


def test_rutas_relativas_y_sin_esquema_se_completan():
    assert imagen_articulo.extraer(_html('<meta property="og:image" content="/img/a.jpg">'),
                                   "https://sitio.com/2026/nota")["url"] == "https://sitio.com/img/a.jpg"
    assert imagen_articulo.extraer(_html('<meta name="twitter:image" content="//cdn.sitio.com/b.png">'),
                                   "https://sitio.com/nota")["url"] == "https://cdn.sitio.com/b.png"


def test_una_url_completa_gana_a_una_relativa_sin_barra():
    # aftermarketinternational.com (Joomla) pone "images/..." relativo a la raíz sin <base>:
    # pegado a la ruta de la nota da 404. La misma foto viene completa más abajo.
    ld = '<script type="application/ld+json">{}</script>'
    html = _html(ld.format('{"image": "images/stories/a.jpg"}')
                 + ld.format('{"image": {"url": "https://sitio.com/images/stories/a.jpg"}}'))
    assert imagen_articulo.extraer(html, "https://sitio.com/seccion/nota.html")["url"] == \
        "https://sitio.com/images/stories/a.jpg"


def test_salta_logos_e_iconos_y_sigue_con_la_siguiente():
    html = _html('<meta property="og:image" content="https://sitio.com/wp-content/logo.png">'
                 '<meta name="twitter:image" content="https://sitio.com/favicon-192.png">',
                 '<article><img src="data:image/gif;base64,R0lG"><img src="https://sitio.com/up/silicone-hose.jpg"></article>')
    assert imagen_articulo.extraer(html, "https://sitio.com/nota")["url"] == "https://sitio.com/up/silicone-hose.jpg"


def test_json_ld_con_graph_e_imagen_objeto():
    ld = {"@graph": [{"@type": "WebPage"}, {"@type": "NewsArticle", "image": {"url": "https://s.com/ld.webp"}}]}
    html = _html(f'<script type="application/ld+json">{json.dumps(ld)}</script>')
    assert imagen_articulo.extraer(html, "https://s.com/n")["url"] == "https://s.com/ld.webp"


@pytest.mark.parametrize("mala", ["http://s.com/a.jpg", "https://s.com/a.svg", "https://s.com/anim.gif",
                                  "https://s.com/images/default.jpg", "javascript:alert(1)"])
def test_sin_imagen_usable_devuelve_none(mala):
    assert imagen_articulo.extraer(_html(f'<meta property="og:image" content="{mala}">'), "https://s.com/n") is None
    assert imagen_articulo.extraer("", "https://s.com/n") is None


def test_el_scraper_guarda_la_imagen_con_el_articulo():
    from afterdrive.ingesta import scraper
    cuerpo = "<article><h1>Frenos</h1>" + "".join(
        f"<p>Párrafo {i}: el mercado de pastillas de freno crece en la región y los distribuidores ajustan stock.</p>"
        for i in range(8)) + "</article>"
    html = _html('<title>Frenos</title><meta property="og:image" content="https://s.com/f.jpg">', cuerpo)
    art = scraper._extraer_articulo(html, "https://s.com/nota")
    assert art and art["imagen"]["url"] == "https://s.com/f.jpg"


# ── Elección para la nota ─────────────────────────────────────────────────────


def _noticia(i, imagen=None, buscada=None):
    return Noticia(id=i, titulo=f"Noticia {i}", cuerpo="x", url=f"https://n.com/{i}",
                   imagen={"url": imagen, "alt": ""} if imagen else None,
                   imagen_buscada=buscada if buscada is not None else imagen is not None)


def test_las_candidatas_son_las_noticias_con_foto_en_orden():
    con = contexto_noticias.con_foto([_noticia(1, buscada=True), _noticia(2, "https://n.com/2.jpg"),
                                      _noticia(3, "https://n.com/3.jpg")])
    assert [n.id for n in con] == [2, 3]
    assert contexto_noticias.imagen_de(con[0]) == {"url": "https://n.com/2.jpg", "alt": "",
                                                   "origen": {"titulo": "Noticia 2", "url": "https://n.com/2"}}
    assert contexto_noticias.con_foto([_noticia(1, buscada=True)]) == []
    assert len(contexto_noticias.con_foto([_noticia(i, f"https://n.com/{i}.jpg") for i in range(9)], limite=4)) == 4


def test_articulos_viejos_se_buscan_una_vez_y_queda_guardado(monkeypatch):
    from afterdrive import db
    from afterdrive.ingesta import scraper
    col = mongomock.MongoClient().db.articulos
    col.insert_many([{"_id": 1}, {"_id": 2}])
    monkeypatch.setattr(db, "col_articulos", col)
    monkeypatch.setattr(contexto_noticias, "_buscar_imagen", _BUSCAR_IMAGEN)
    paginas = {"https://n.com/1": _html(), "https://n.com/2": _html('<meta property="og:image" content="https://n.com/2.jpg">')}
    pedidas = []
    monkeypatch.setattr(scraper, "descargar", lambda url: pedidas.append(url) or paginas[url])
    con = contexto_noticias.con_foto([_noticia(1), _noticia(2)])
    assert con[0].imagen["url"] == "https://n.com/2.jpg" and pedidas == ["https://n.com/1", "https://n.com/2"]
    assert col.find_one({"_id": 1})["imagen"] is None   # buscada y sin foto: no se vuelve a descargar
    assert col.find_one({"_id": 2})["imagen"]["url"] == "https://n.com/2.jpg"


def test_como_mucho_tres_descargas_por_nota_y_si_la_pagina_no_responde_no_se_marca(monkeypatch):
    from afterdrive import db
    from afterdrive.ingesta import scraper
    col = mongomock.MongoClient().db.articulos
    monkeypatch.setattr(db, "col_articulos", col)
    monkeypatch.setattr(contexto_noticias, "_buscar_imagen", _BUSCAR_IMAGEN)
    pedidas = []
    monkeypatch.setattr(scraper, "descargar", lambda url: pedidas.append(url))
    assert contexto_noticias.con_foto([_noticia(i) for i in range(5)]) == []
    assert len(pedidas) == 3 and col.count_documents({"imagen": {"$exists": True}}) == 0


def test_desde_doc_distingue_sin_buscar_de_buscada_sin_foto():
    assert contexto_noticias._desde_doc({"_id": 1}).imagen_buscada is False
    n = contexto_noticias._desde_doc({"_id": 1, "imagen": None})
    assert n.imagen_buscada is True and n.imagen is None
    assert contexto_noticias._desde_doc({"_id": 1, "imagen": {"url": "https://a.com/x.jpg"}}).imagen["url"] == "https://a.com/x.jpg"


# ── Revisión y HubSpot ────────────────────────────────────────────────────────


@pytest.fixture
def base():
    return mongomock.MongoClient().db


@pytest.fixture
def nota(base):
    return str(base.notas_fase2.insert_one({
        "contenido": "# Frenos en el mostrador\n\nTexto.", "estado": "aprobada", "categorias": ["frenos"],
        "fuentes": [{"titulo": "Frasle amplía", "url": "https://n.com/1", "imagen": "https://n.com/1.jpg"},
                    {"titulo": "Sin foto", "url": "https://n.com/2"}],
        "imagen": {"url": "https://n.com/1.jpg", "alt": "Frenos", "origen": {"titulo": "Frasle amplía", "url": "https://n.com/1"}},
    }).inserted_id)


def test_la_vista_previa_ofrece_las_fotos_de_las_noticias(base, nota):
    previa = historial.vista_previa("notas_fase2", nota, base=base)
    assert previa["imagen"]["url"] == "https://n.com/1.jpg"
    assert previa["imagenes_noticias"] == [{"url": "https://n.com/1.jpg", "titulo": "Frasle amplía", "noticia": "https://n.com/1"}]


def test_elegir_la_foto_de_una_noticia_recuerda_de_cual_es(base, nota):
    historial.cambiar_imagen("notas_fase2", nota, "https://otra.com/x.jpg", "x", base=base)
    assert base.notas_fase2.find_one({"_id": ObjectId(nota)})["imagen"] == {"url": "https://otra.com/x.jpg", "alt": "x"}
    historial.cambiar_imagen("notas_fase2", nota, "https://n.com/1.jpg", "Frenos", base=base)
    assert base.notas_fase2.find_one({"_id": ObjectId(nota)})["imagen"]["origen"]["url"] == "https://n.com/1"


class RespImg:
    def __init__(self, status=200, contenido=JPG, tipo="image/jpeg", location=None):
        self.status_code, self._contenido = status, contenido
        self.headers = {"Content-Type": tipo, **({"Location": location} if location else {})}

    def iter_content(self, n):
        yield self._contenido


@pytest.fixture
def hubspot_falso(monkeypatch):
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat")
    monkeypatch.setenv("HUBSPOT_BLOG_PRUEBAS", "1")
    from afterdrive.ingesta import scraper
    monkeypatch.setattr(scraper, "url_publica", lambda url: True)
    enviados = []
    monkeypatch.setattr(hubspot, "enviar", lambda doc, publicar=False: enviados.append(doc) or
                        {"id": "9", "url": "https://blog/x", "estado": "DRAFT", "slug": "x"})
    return enviados


def test_al_enviar_se_copia_la_foto_a_hubspot_una_sola_vez(base, nota, monkeypatch, hubspot_falso):
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: RespImg())
    subidas = []
    monkeypatch.setattr(hubspot, "subir_imagen", lambda c, m, n: subidas.append((c, m, n)) or "https://hs/img.jpg")
    item = historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert subidas == [(JPG, "image/jpeg", f"nota-{nota}.jpg")] and "aviso" not in item
    assert hubspot_falso[0]["imagen"]["hubspot_url"] == "https://hs/img.jpg"
    guardada = base.notas_fase2.find_one({"_id": ObjectId(nota)})["imagen"]
    assert guardada["hubspot_url"] == "https://hs/img.jpg" and guardada["url"] == "https://n.com/1.jpg"
    historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert len(subidas) == 1


def test_hubspot_usa_la_copia_y_si_no_hay_el_link_original(monkeypatch):
    monkeypatch.delenv("HUBSPOT_IMAGEN_DEFAULT", raising=False)
    assert hubspot._imagen({"imagen": {"url": "https://n.com/1.jpg", "hubspot_url": "https://hs/1.jpg"}}, "T")["url"] == "https://hs/1.jpg"
    assert hubspot._imagen({"imagen": {"url": "https://n.com/1.jpg"}}, "T") == {"url": "https://n.com/1.jpg", "alt": "T"}


@pytest.mark.parametrize("resp, texto", [
    (RespImg(404), "404"), (RespImg(tipo="text/html"), "no es una imagen"), (RespImg(tipo="image/svg+xml"), "no es una imagen"),
    (RespImg(contenido=b""), "vacía"), (RespImg(302, location="https://127.0.0.1/x.jpg"), "https pública"),
])
def test_si_no_se_puede_bajar_del_sitio_queda_afuera_para_que_no_salga_rota(base, nota, monkeypatch, hubspot_falso,
                                                                           resp, texto):
    # Antes iba con el link original y, si el sitio bloquea que otros muestren sus fotos, salía rota.
    monkeypatch.delenv("HUBSPOT_IMAGEN_DEFAULT", raising=False)
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: resp)
    monkeypatch.setattr(hubspot, "subir_imagen", lambda c, m, n: pytest.fail("no debería subir"))
    item = historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert texto in item["aviso"] and "afuera" in item["aviso"]
    assert len(hubspot_falso) == 1 and hubspot._imagen(hubspot_falso[0], "T") == {}
    assert base.notas_fase2.find_one({"_id": ObjectId(nota)})["imagen"]["copia_fallida"]


def test_si_falla_hubspot_y_no_la_foto_va_con_el_link_original(base, nota, monkeypatch, hubspot_falso):
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: RespImg())

    def sin_scope(c, m, n):
        raise hubspot.ErrorHubSpot("la app privada necesita el scope 'files'")
    monkeypatch.setattr(hubspot, "subir_imagen", sin_scope)
    item = historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert "link original" in item["aviso"] and "afuera" not in item["aviso"]
    assert hubspot._imagen(hubspot_falso[0], "T")["url"] == "https://n.com/1.jpg"


def test_sin_el_scope_files_se_avisa_una_vez_y_no_se_reintenta_con_cada_foto(base, nota, monkeypatch, hubspot_falso):
    base.notas_fase2.update_one({"_id": ObjectId(nota)}, {"$set": {"imagenes_cuerpo": [
        {"url": f"https://n.com/{i}.jpg", "alt": "x"} for i in (2, 3, 4)]}})
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: RespImg())
    intentos = []

    def sin_scope(c, m, n):
        intentos.append(n)
        raise hubspot.SinPermisoArchivos(hubspot.AYUDA_SCOPE_ARCHIVOS)
    monkeypatch.setattr(hubspot, "subir_imagen", sin_scope)
    item = historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert len(intentos) == 1
    assert item["aviso"].count("scope 'files'") == 1 and "link original" in item["aviso"]
    assert "Ámbitos" in item["aviso"] and "afuera" not in item["aviso"]
    assert len(hubspot.imagenes_cuerpo(hubspot_falso[0])) == 3


def test_el_aviso_de_scope_nombra_lo_que_pide_hubspot(monkeypatch):
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat")

    class Resp:
        status_code = 403

        def json(self):
            return {"category": "MISSING_SCOPES", "errors": [{"context": {"requiredScopes": ["files"]}}]}
    monkeypatch.setitem(hubspot._transporte, "subir", lambda *a, **kw: Resp())
    with pytest.raises(hubspot.SinPermisoArchivos, match=r"HubSpot pide: files"):
        hubspot.subir_imagen(b"x", "image/png", "a.png")


def test_al_reenviar_una_que_ahora_se_copia_vuelve_al_post(base, nota, monkeypatch, hubspot_falso):
    base.notas_fase2.update_one({"_id": ObjectId(nota)}, {"$set": {"imagen.copia_fallida": "404"}})
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: RespImg())
    monkeypatch.setattr(hubspot, "subir_imagen", lambda c, m, n: "https://hs/1.jpg")
    item = historial.enviar_a_hubspot("notas_fase2", nota, publicar=False, base=base)
    assert "aviso" not in item and hubspot._imagen(hubspot_falso[0], "T")["url"] == "https://hs/1.jpg"
    assert "copia_fallida" not in base.notas_fase2.find_one({"_id": ObjectId(nota)})["imagen"]


def test_en_el_cuerpo_no_van_las_que_no_se_pudieron_copiar_ni_rutas_del_servidor():
    nota = {"imagenes_cuerpo": [{"url": "https://n.com/1.jpg", "copia_fallida": "403"},
                                {"url": "/api/imagenes/abc"},
                                {"url": "/api/imagenes/def", "hubspot_url": "https://hs/def.jpg"},
                                {"url": "https://n.com/4.jpg"}]}
    assert [im["url"] for im in hubspot.imagenes_cuerpo(nota)] == ["https://hs/def.jpg", "https://n.com/4.jpg"]
    # La vista previa del dashboard (con sesión) sí muestra la subida: se copia a HubSpot al publicar.
    assert [im["url"] for im in hubspot.imagenes_cuerpo(nota, locales=True)] == [
        "/api/imagenes/abc", "https://hs/def.jpg", "https://n.com/4.jpg"]


def test_la_descarga_valida_cada_redireccion_contra_la_red_interna(monkeypatch):
    from afterdrive.ingesta import scraper
    monkeypatch.setattr(scraper, "url_publica", lambda url: "interno" not in url)
    saltos = iter([RespImg(301, location="https://interno.local.com/x.jpg")])
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: next(saltos))
    with pytest.raises(imagen_web.ErrorDescarga, match="https pública"):
        imagen_web.descargar("https://n.com/1.jpg")


def test_una_imagen_demasiado_pesada_no_se_copia(monkeypatch):
    from afterdrive.ingesta import scraper
    monkeypatch.setattr(scraper, "url_publica", lambda url: True)
    monkeypatch.setattr(imagen_web, "MAX_BYTES", 3)
    monkeypatch.setitem(imagen_web._transporte, "get", lambda url, **kw: RespImg())
    with pytest.raises(imagen_web.ErrorDescarga, match="MB"):
        imagen_web.descargar("https://n.com/1.jpg")


def test_subir_imagen_a_hubspot(monkeypatch):
    class Resp:
        def __init__(self, status=200, body=None):
            self.status_code, self._body, self.text = status, body or {}, ""

        def json(self):
            return self._body
    monkeypatch.setenv("HUBSPOT_TOKEN", "pat")
    llamadas = []
    monkeypatch.setitem(hubspot._transporte, "subir", lambda url, **kw: llamadas.append((url, kw)) or
                        Resp(body={"url": "https://f.hubspotusercontent.com/a.jpg"}))
    assert hubspot.subir_imagen(JPG, "image/jpeg", "nota.jpg") == "https://f.hubspotusercontent.com/a.jpg"
    url, kw = llamadas[0]
    assert url == hubspot.API_ARCHIVOS and kw["files"]["file"] == ("nota.jpg", JPG, "image/jpeg")
    assert json.loads(kw["data"]["options"])["access"] == "PUBLIC_INDEXABLE"
    monkeypatch.setitem(hubspot._transporte, "subir", lambda url, **kw: Resp(403))
    with pytest.raises(hubspot.ErrorHubSpot, match="files"):
        hubspot.subir_imagen(JPG, "image/jpeg", "nota.jpg")


# ── Elección con IA ───────────────────────────────────────────────────────────


@pytest.fixture
def ia_fotos(monkeypatch):
    """IA paga con visión, descargas falsas y la respuesta del modelo a elección."""
    from afterdrive.generacion import imagen_destacada  # noqa: F401
    from afterdrive.ia import llm
    monkeypatch.setattr(llm, "ve_imagenes", lambda: True)
    descargas, pedidos = {}, []

    def descargar(url, max_bytes=None):
        if url in descargas:
            raise descargas[url]
        return JPG, "image/jpeg"
    monkeypatch.setattr(imagen_web, "descargar", descargar)

    def responder(texto):
        def completar(system, user, **kw):
            pedidos.append({"system": system, "user": user, **kw})
            r = texto.pop(0) if isinstance(texto, list) else texto   # una lista: una respuesta por pedido
            if isinstance(r, Exception):
                raise r
            return r
        monkeypatch.setattr(llm, "completar", completar)
    return responder, descargas, pedidos


def _con_fotos(n):
    return [_noticia(i, f"https://n.com/{i}.jpg") for i in range(1, n + 1)]


def test_la_ia_elige_la_foto_mas_apta(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder('{"fotos": [{"n": 1, "apta": false, "motivo": "Es un logo."}, {"n": 2, "apta": true, "motivo": "Un depósito."}],'
              ' "elegida": 2}')
    e = imagen_destacada.elegir(_con_fotos(2), "Stock en el depósito", "La rotación manda")
    assert e.metodo == "ia" and e.imagen["url"] == "https://n.com/2.jpg"
    assert e.veredictos["https://n.com/1.jpg"] == {"apta": False, "personas": False, "motivo": "Es un logo."}
    assert pedidos[0]["tarea"] == "clasificacion" and len(pedidos[0]["imagenes"]) == 2
    assert "Stock en el depósito" in pedidos[0]["user"] and "Noticia 2" in pedidos[0]["user"]


def test_si_la_ia_las_descarta_todas_va_la_primera_que_se_pueda_bajar(ia_fotos):
    """Una nota nunca sale sin destacada mientras haya una foto: va con aviso para cambiarla al revisar."""
    from afterdrive.generacion import imagen_destacada
    responder, descargas, _ = ia_fotos
    responder('{"fotos": [{"n": 1, "apta": false, "motivo": "Banner publicitario."}, '
              '{"n": 2, "apta": false, "motivo": "Logo."}], "elegida": null}')
    descargas["https://n.com/1.jpg"] = imagen_web.ErrorDescarga("respondió 404")   # la 1 está rota
    e = imagen_destacada.elegir(_con_fotos(2), "T")
    assert e.imagen["url"] == "https://n.com/2.jpg"
    assert "Ninguna foto pasó la revisión" in e.motivo and e.veredictos["https://n.com/2.jpg"]["apta"] is False


def test_si_todas_las_fotos_ya_estan_en_otras_notas_repite_una_antes_que_quedar_sin_imagen(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    responder('{"fotos": [], "elegidas": []}')
    usadas = {"https://n.com/1.jpg", "https://n.com/2.jpg"}
    e = imagen_destacada.elegir(_con_fotos(2), "T", excluir=usadas)
    assert e.imagen["url"] == "https://n.com/1.jpg" and e.metodo == "ultimo-recurso"


def test_sin_ninguna_foto_que_se_pueda_bajar_no_inventa_una(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, descargas, _ = ia_fotos
    responder('{"fotos": [], "elegidas": []}')
    descargas["https://n.com/1.jpg"] = imagen_web.ErrorDescarga("respondió 404")
    e = imagen_destacada.elegir(_con_fotos(1), "T")
    assert e.imagen is None and e.imagenes == []


@pytest.mark.parametrize("falla", ["no es json", RuntimeError("Bedrock caído")])
@pytest.mark.parametrize("vision", [True, False])
def test_si_la_ia_falla_dos_veces_van_las_primeras_sin_evaluar(monkeypatch, ia_fotos, falla, vision):
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm
    responder, _, pedidos = ia_fotos
    monkeypatch.setattr(llm, "ve_imagenes", lambda: vision)
    responder(falla)
    e = imagen_destacada.elegir(_con_fotos(2), "T", respaldo=lambda r: pytest.fail("Sin IA no se sigue buscando"))
    assert len(pedidos) == 2                                             # reintentó una vez
    assert e.metodo == "sin-evaluar" and e.imagen["url"] == "https://n.com/1.jpg" and len(e.imagenes) == 2
    assert "sin evaluar" in e.motivo


def test_si_la_ia_falla_una_vez_el_reintento_elige(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder(["no es json", '{"fotos": [{"n": 1, "apta": false}, {"n": 2, "apta": true, "portada": true}], '
                             '"elegidas": [2]}'])
    e = imagen_destacada.elegir(_con_fotos(2), "T", cantidad=1)
    assert len(pedidos) == 2 and e.imagen["url"] == "https://n.com/2.jpg"
    # El reintento va sin las imágenes: Bedrock a veces rechaza el lote por su tamaño.
    assert "imagenes" in pedidos[0] and "imagenes" not in pedidos[1] and e.metodo == "ia-texto"


def test_una_foto_sin_veredicto_explicito_no_se_usa(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    # La IA puso la segunda entre las elegidas, pero no la evaluó.
    responder('{"fotos": [{"n": 1, "apta": true, "portada": true}], "elegidas": [2, 1]}')
    e = imagen_destacada.elegir(_con_fotos(2), "T", cantidad=1)
    assert e.imagen["url"] == "https://n.com/1.jpg"
    assert e.veredictos["https://n.com/2.jpg"]["apta"] is False


def test_si_falla_una_busqueda_posterior_conserva_solo_las_fotos_aprobadas(monkeypatch, ia_fotos):
    from afterdrive.generacion import contexto_noticias, imagen_destacada
    responder, _, pedidos = ia_fotos
    monkeypatch.setattr(contexto_noticias, "mas_fotos", lambda *a, **kw: [])
    responder(['{"fotos": [{"n": 1, "apta": true, "portada": true}], "elegidas": [1]}',
               RuntimeError("Servicio caído"), RuntimeError("Servicio caído")])
    e = imagen_destacada.elegir(_con_fotos(1), "T", cantidad=2,
                              extra=lambda: [_noticia(9, "https://n.com/9.jpg")],
                              respaldo=lambda r: pytest.fail("Sin IA no se sigue buscando"))
    # Ya había una aprobada: la sin evaluar no se mezcla.
    assert len(pedidos) == 3 and [im["url"] for im in e.imagenes] == ["https://n.com/1.jpg"]
    assert "sin evaluar" in e.motivo


@pytest.mark.parametrize("vision", [True, False])
def test_descarta_grupos_sin_relacion_con_la_nota_aunque_vengan_de_sus_noticias(monkeypatch, ia_fotos, vision):
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm, redaccion
    responder, _, pedidos = ia_fotos
    monkeypatch.setattr(llm, "ve_imagenes", lambda: vision)
    noticias = _con_fotos(2)
    noticias[0].imagen["alt"] = "Multitud de asistentes posando en una feria"
    noticias[1].imagen["alt"] = "Pastillas de freno y discos sobre una mesa de trabajo"
    responder(json.dumps({"fotos": [
        {"n": 1, "apta": False, "portada": False, "personas": True,
         "motivo": "Un grupo posando no muestra las pastillas de freno de la nota."},
        {"n": 2, "apta": True, "portada": True, "personas": False,
         "motivo": "Muestra las pastillas y discos cuyo desgaste explica la nota."}], "elegidas": [1, 2]}))
    e = imagen_destacada.elegir(noticias, "Cómo detectar desgaste en pastillas de freno",
                              "Inspección de pastillas y discos", cantidad=1)
    assert e.imagen["url"] == noticias[1].imagen["url"] and e.cuerpo == []
    assert e.veredictos[noticias[0].imagen["url"]]["apta"] is False
    assert redaccion.PIEZAS["imagenes"] in pedidos[0]["system"]
    assert "Pertenecer al sector automotor NO alcanza" in pedidos[0]["system"]
    assert "Es preferible usar menos imágenes" in pedidos[0]["system"]
    assert "pastillas de freno" in pedidos[0]["user"]


def test_una_foto_que_no_se_puede_descargar_no_se_elige(ia_fotos):
    # Antes completaba los lugares que faltaban, juzgada por su texto, y en HubSpot salía rota.
    from afterdrive.generacion import imagen_destacada
    responder, descargas, pedidos = ia_fotos
    descargas["https://n.com/1.jpg"] = imagen_web.ErrorDescarga("el sitio respondió 403")
    responder('{"fotos": [{"n": 1, "apta": true, "motivo": "Taller."}], "elegidas": [1]}')
    e = imagen_destacada.elegir(_con_fotos(2), "T")
    assert [i["url"] for i in e.imagenes] == ["https://n.com/2.jpg"] and len(pedidos) == 1
    assert e.veredictos["https://n.com/1.jpg"]["apta"] is False
    assert "403" in e.veredictos["https://n.com/1.jpg"]["motivo"]


def test_si_ninguna_se_descarga_no_se_elige_ninguna(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, descargas, pedidos = ia_fotos
    for i in (1, 2):
        descargas[f"https://n.com/{i}.jpg"] = imagen_web.ErrorDescarga("el sitio respondió 404")
    responder('{"fotos": [], "elegidas": []}')
    e = imagen_destacada.elegir(_con_fotos(2), "T")
    assert e.imagenes == [] and pedidos == [] and "descargar" in e.motivo


def test_sin_api_paga_las_elegidas_que_no_se_pueden_bajar_se_descartan(monkeypatch):
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm
    monkeypatch.setattr(llm, "ve_imagenes", lambda: False)
    monkeypatch.setattr(imagen_destacada, "_bajables", _BAJABLES)
    monkeypatch.setattr(contexto_noticias, "refrescar_imagen", lambda n: None)

    def descargar(url, max_bytes=None):
        if url.endswith("1.jpg"):
            raise imagen_web.ErrorDescarga("el sitio respondió 403")
        return JPG, "image/jpeg"
    monkeypatch.setattr(imagen_web, "descargar", descargar)
    monkeypatch.setattr(llm, "completar", lambda *a, **k: (
        '{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}, {"n": 2, "apta": true, "motivo": "ok"}],'
        ' "elegidas": [1, 2]}'))
    e = imagen_destacada.elegir(_con_fotos(2), "T")
    assert [i["url"] for i in e.imagenes] == ["https://n.com/2.jpg"]
    assert e.veredictos["https://n.com/1.jpg"]["apta"] is False

def test_sin_api_paga_la_ia_juzga_sin_ver_y_descarta_las_que_no_tienen_que_ver(monkeypatch):
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm
    monkeypatch.setattr(llm, "ve_imagenes", lambda: False)
    pedidos = []

    def completar(system, user, **kw):
        pedidos.append({"system": system, "user": user, **kw})
        return ('{"fotos": [{"n": 1, "apta": false, "motivo": "Es de otra noticia: elecciones."},'
                ' {"n": 2, "apta": true, "motivo": "Pastillas de freno."}], "elegidas": [2]}')
    monkeypatch.setattr(llm, "completar", completar)
    e = imagen_destacada.elegir(_con_fotos(2), "Pastillas de freno: suben las ventas")
    assert e.metodo == "ia-texto" and [i["url"] for i in e.imagenes] == ["https://n.com/2.jpg"]
    assert "imagenes" not in pedidos[0] and "SIN verlas" in pedidos[0]["system"] and "2.jpg" in pedidos[0]["user"]
    assert imagen_destacada.elegir([], "T").metodo == "ninguna"


def test_elige_hasta_cinco_en_orden_sin_repetir(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    fotos = ", ".join(f'{{"n": {i}, "apta": true, "motivo": "ok"}}' for i in range(1, 8))
    responder('{"fotos": [' + fotos + '], "elegidas": [4, 2, 2, 5, 1, 7, 3]}')
    e = imagen_destacada.elegir(_con_fotos(7), "T")
    assert [i["url"] for i in e.imagenes] == [f"https://n.com/{i}.jpg" for i in (4, 2, 5, 1, 7)]
    assert e.imagen["url"] == "https://n.com/4.jpg" and len(e.cuerpo) == 4 and not e.motivo


def test_extrae_varias_fotos_de_la_pagina_sin_miniaturas_ni_repetidas():
    html = _html('<meta property="og:image" content="https://s.com/f/portada.jpg">'
                 '<meta property="og:image:alt" content="Portada">',
                 '<article><img src="/f/portada-300x200.jpg"><img src="https://s.com/f/taller.jpg" alt="Taller">'
                 '<img src="https://s.com/f/mini.jpg" width="80"><img src="https://s.com/logo.png">'
                 '<img data-src="https://s.com/f/deposito.webp" alt="Depósito"></article>')
    assert imagen_articulo.extraer_todas(html, "https://s.com/nota") == [
        {"url": "https://s.com/f/portada.jpg", "alt": "Portada"}, {"url": "https://s.com/f/taller.jpg", "alt": "Taller"},
        {"url": "https://s.com/f/deposito.webp", "alt": "Depósito"}]
    assert imagen_articulo.extraer(html, "https://s.com/nota")["url"] == "https://s.com/f/portada.jpg"


def test_las_otras_fotos_de_una_noticia_tambien_son_candidatas(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    n = _noticia(1, "https://n.com/1.jpg")
    n.imagenes = [{"url": "https://n.com/1.jpg", "alt": ""}, {"url": "https://n.com/1b.jpg", "alt": "b"}]
    responder('{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}, {"n": 2, "apta": true, "motivo": "ok"}], "elegidas": [2, 1]}')
    e = imagen_destacada.elegir([n], "T")
    assert [i["url"] for i in e.imagenes] == ["https://n.com/1b.jpg", "https://n.com/1.jpg"]
    assert len(pedidos[0]["imagenes"]) == 2 and "Se consiguieron 2 de 5" in e.motivo


def test_si_las_noticias_no_alcanzan_completa_con_bancos_de_imagenes(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    banco = [Noticia(id=None, titulo=f"Banco {i}", cuerpo="", url=f"https://banco/{i}", refrescable=False,
                     imagen={"url": f"https://banco/{i}.jpg", "alt": "", "credito": "Foto: X", "atribucion": i == 1})
             for i in range(1, 5)]
    rondas = []

    def respaldo(ronda):
        rondas.append(ronda)
        return banco[ronda * 2:ronda * 2 + 2]
    responder(['{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}], "elegidas": [1]}',
               '{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}, {"n": 2, "apta": false, "motivo": "no"}], "elegidas": [1]}',
               '{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}, {"n": 2, "apta": true, "motivo": "ok"}], "elegidas": [1, 2]}'])
    e = imagen_destacada.elegir(_con_fotos(1), "T", cantidad=4, respaldo=respaldo)
    assert rondas[:2] == [0, 1] and len(pedidos) == 3
    assert [i["url"] for i in e.imagenes] == ["https://n.com/1.jpg", "https://banco/1.jpg", "https://banco/3.jpg",
                                              "https://banco/4.jpg"]
    assert e.cuerpo[0]["credito"] == "Foto: X" and e.cuerpo[0]["atribucion"] is True


def test_una_foto_que_pide_credito_es_portada_solo_si_no_hay_otra_y_lleva_su_credito(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    banco = [Noticia(id=None, titulo="Banco", cuerpo="", url="https://banco/1", refrescable=False,
                     imagen={"url": "https://banco/1.jpg", "alt": "", "credito": "Foto: Ana / CC BY", "atribucion": True})]
    responder(['{"fotos": [], "elegidas": []}', '{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}], "elegidas": [1]}'])
    e = imagen_destacada.elegir(_con_fotos(1), "T", cantidad=1, respaldo=lambda r: banco)
    assert e.portada_forzada and e.imagen["url"] == "https://banco/1.jpg" and e.cuerpo == []
    assert ">Foto de portada: Ana / CC BY</small>" in hubspot._cuerpo("<p>a</p>", {"imagen": e.imagen}, "es")
    # Con otra foto apta, la que pide crédito va dentro del texto con su crédito.
    html = hubspot.con_imagenes("<p>a</p>", hubspot.imagenes_cuerpo({"imagenes_cuerpo": [banco[0].imagen]}))
    assert ">Foto: Ana / CC BY</small>" in html


def test_banco_commons_filtra_licencias_y_marca_las_que_piden_credito(monkeypatch):
    from afterdrive.generacion import imagenes_respaldo

    def pagina(i, licencia, ancho=1600, mime="image/jpeg"):
        return {"index": i, "title": f"File:Foto_{i}.jpg", "imageinfo": [{
            "mime": mime, "width": ancho, "thumburl": f"https://upload.wikimedia.org/{i}.jpg",
            "descriptionurl": f"https://commons.wikimedia.org/wiki/File:Foto_{i}.jpg",
            "extmetadata": {"LicenseShortName": {"value": licencia}, "Artist": {"value": "<a>Ana</a>"}}}]}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"query": {"pages": {str(i): p for i, p in enumerate([
                pagina(1, "CC BY-SA 4.0"), pagina(2, "Public domain"), pagina(3, "CC BY-NC 2.0"),
                pagina(4, "CC0", ancho=300), pagina(5, "CC0", mime="image/svg+xml")])}}}
    monkeypatch.setattr(imagenes_respaldo, "_transporte", {"get": lambda url, **kw: Resp()})
    monkeypatch.delenv("PEXELS_API_KEY", raising=False)
    fotos = imagenes_respaldo.buscar("brake pads")
    assert [f.imagen["url"] for f in fotos] == ["https://upload.wikimedia.org/1.jpg", "https://upload.wikimedia.org/2.jpg"]
    assert fotos[0].imagen["atribucion"] is True and "Ana" in fotos[0].imagen["credito"]
    assert "atribucion" not in fotos[1].imagen and fotos[1].refrescable is False


def test_las_busquedas_del_banco_son_las_de_la_ia_y_despues_las_del_sector(monkeypatch):
    from afterdrive.generacion import imagenes_respaldo
    from afterdrive.ia import llm
    monkeypatch.setattr(llm, "completar", lambda s, u, **kw: '{"consultas": ["brake pads", "auto parts"]}')
    c = imagenes_respaldo.consultas("Pastillas de freno")
    assert c[0] == "brake pads" and c.count("auto parts") == 1 and "car repair workshop" in c
    monkeypatch.setattr(llm, "completar", lambda s, u, **kw: "nada")
    assert imagenes_respaldo.consultas("T") == imagenes_respaldo.CONSULTAS_SECTOR


def test_las_imagenes_del_cuerpo_se_reparten_entre_las_secciones():
    html = "<p>intro</p>" + "".join(f"<h3>S{i}</h3><p>t{i}</p>" for i in range(1, 7))
    imgs = [{"url": "https://h/a.jpg", "alt": "A"}, {"url": "https://h/b.jpg", "alt": 'B "x"'}]
    r = hubspot.con_imagenes(html, imgs)
    assert r.index("a.jpg") < r.index("<h3>S3</h3>") and r.index("<h3>S2</h3>") < r.index("a.jpg")
    assert r.index("<h3>S4</h3>") < r.index("b.jpg") < r.index("<h3>S5</h3>")
    assert 'alt="B &quot;x&quot;"' in r and r.index("<h3>S1</h3>") < r.index("a.jpg")
    corto = hubspot.con_imagenes("<p>uno</p><p>dos</p>", imgs[:1])
    assert corto.startswith("<p>uno</p><p><img")
    assert hubspot.con_imagenes(html, []) == html


def test_al_enviar_se_copian_las_tres_y_van_en_el_cuerpo(base, nota, monkeypatch, hubspot_falso):
    base.notas_fase2.update_one({"_id": ObjectId(nota)}, {"$set": {"imagenes_cuerpo": [
        {"url": "https://n.com/2.jpg", "alt": "dos"}, {"url": "https://n.com/3.jpg", "alt": "tres"}]}})
    subidas = []
    monkeypatch.setattr(imagen_web, "descargar", lambda url, max_bytes=None: (JPG, "image/jpeg"))
    monkeypatch.setattr(hubspot, "subir_imagen", lambda c, m, nombre: subidas.append(nombre) or f"https://hs/{nombre}")
    historial.enviar_a_hubspot("notas_fase2", nota, False, base=base)
    assert len(subidas) == 3
    doc = base.notas_fase2.find_one()
    assert [im["hubspot_url"] for im in doc["imagenes_cuerpo"]] == [f"https://hs/{n}" for n in subidas[1:]]


def test_una_foto_que_ya_no_responde_se_busca_de_nuevo_en_su_pagina(ia_fotos, monkeypatch):
    from afterdrive.generacion import imagen_destacada
    responder, descargas, pedidos = ia_fotos
    descargas["https://n.com/1.jpg"] = imagen_web.ErrorDescarga("el sitio respondió 404")
    leidas = []

    def refrescar(n):
        leidas.append(n.url)
        n.imagen = {"url": "https://n.com/1-nueva.jpg", "alt": ""}
        return n.imagen
    monkeypatch.setattr(contexto_noticias, "refrescar_imagen", refrescar)
    responder('{"fotos": [{"n": 1, "apta": true, "motivo": "Taller."}], "elegidas": [1]}')
    e = imagen_destacada.elegir(_con_fotos(1), "T")
    assert leidas and e.imagen["url"] == "https://n.com/1-nueva.jpg" and len(pedidos[0]["imagenes"]) == 1


def test_si_no_alcanzan_se_buscan_en_otras_noticias_del_tema(ia_fotos, monkeypatch):
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm
    _, _, pedidos = ia_fotos
    respuestas = iter(['{"fotos": [{"n": 1, "apta": false, "motivo": "Billetes de dólar."}], "elegidas": []}',
                       '{"fotos": [{"n": 1, "apta": true, "motivo": "Devoluciones."}, {"n": 2, "apta": true, "motivo": "ok"}],'
                       ' "elegidas": [2, 1]}'])
    monkeypatch.setattr(llm, "completar", lambda system, user, **kw: pedidos.append(kw) or next(respuestas))
    otras = [_noticia(i, f"https://n.com/{i}.jpg") for i in (7, 8)]
    e = imagen_destacada.elegir(_con_fotos(1), "Devoluciones en marketplaces", extra=lambda: otras)
    assert [i["url"] for i in e.imagenes] == ["https://n.com/8.jpg", "https://n.com/7.jpg"]
    assert e.veredictos["https://n.com/1.jpg"]["apta"] is False and len(pedidos) == 2


def test_no_repite_fotos_que_ya_estan_en_otras_notas(ia_fotos):
    # Con todas las noticias ya usadas, las notas salen de las mismas noticias: sus fotos no se repiten.
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder('{"fotos": [{"n": 1, "apta": true, "motivo": "ok"}], "elegidas": [1]}')
    e = imagen_destacada.elegir(_con_fotos(3), "T", excluir={"https://n.com/1.jpg", "https://n.com/2.jpg"})
    assert [i["url"] for i in e.imagenes] == ["https://n.com/3.jpg"] and len(pedidos[0]["imagenes"]) == 1
    # Si no hay ninguna otra, se repite antes que dejar la nota sin imagen (con aviso para revisarla).
    sin = imagen_destacada.elegir(_con_fotos(1), "T", excluir={"https://n.com/1.jpg"})
    assert [i["url"] for i in sin.imagenes] == ["https://n.com/1.jpg"] and "otras notas" in sin.motivo
    assert sin.metodo == "ultimo-recurso"


def _foto(n, personas, apta=True):
    return f'{{"n": {n}, "apta": {str(apta).lower()}, "personas": {str(personas).lower()}, "motivo": "m"}}'


def test_la_portada_nunca_tiene_personas(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    # Las dos primeras elegidas tienen personas: la portada es la tercera y ellas van al texto.
    responder(f'{{"fotos": [{_foto(1, True)}, {_foto(2, True)}, {_foto(3, False)}], "elegidas": [1, 2, 3]}}')
    e = imagen_destacada.elegir(_con_fotos(3), "T")
    assert e.imagen["url"] == "https://n.com/3.jpg"
    assert [i["url"] for i in e.cuerpo] == ["https://n.com/1.jpg", "https://n.com/2.jpg"]
    assert e.veredictos["https://n.com/1.jpg"]["personas"] is True
    # Una apta sin personas que la IA no eligió entra igual como portada.
    responder(f'{{"fotos": [{_foto(1, True)}, {_foto(2, True)}, {_foto(3, False)}], "elegidas": [1, 2]}}')
    e = imagen_destacada.elegir(_con_fotos(3), "T", cantidad=2)
    assert e.imagen["url"] == "https://n.com/3.jpg" and [i["url"] for i in e.cuerpo] == ["https://n.com/1.jpg"]


@pytest.mark.parametrize("vision", [True, False])
def test_el_pedido_de_imagenes_guardado_se_usa_al_activar_la_copia(monkeypatch, ia_fotos, vision):
    from afterdrive import prompts_ia
    from afterdrive.generacion import imagen_destacada
    from afterdrive.ia import llm, redaccion

    responder, _, pedidos = ia_fotos
    nuevo = "## Imágenes\n- Se permiten personas en portada y en el cuerpo. Priorizá talleres {reales}."
    monkeypatch.setattr(llm, "disponible", lambda: True)
    responder(json.dumps({"cambios": [{"clave": "imagenes", "contenido": nuevo}]}))
    m = prompts_ia.mejorar("Permití personas en las imágenes de portada")
    assert m["cambios"][0]["aplicado"] and redaccion.texto("imagenes") == redaccion.PIEZAS["imagenes"]
    prompts_ia.usar("ia")
    monkeypatch.setattr(llm, "ve_imagenes", lambda: vision)
    responder('{"fotos": [{"n": 1, "apta": true, "personas": true, "portada": true}], "elegidas": [1]}')
    e = imagen_destacada.elegir(_con_fotos(1), "Mecánicos en el taller", cantidad=1)
    assert e.imagen["url"] == "https://n.com/1.jpg" and e.veredictos[e.imagen["url"]]["personas"]
    assert nuevo in pedidos[-1]["system"] and "portada no puede" not in pedidos[-1]["system"]
    assert e.metodo == ("ia" if vision else "ia-texto")
    prompts_ia.usar("actuales")
    imagen_destacada.elegir(_con_fotos(1), "Taller", cantidad=1)
    assert redaccion.PIEZAS["imagenes"] in pedidos[-1]["system"] and nuevo not in pedidos[-1]["system"]


def test_la_restriccion_de_portada_se_respeta_aunque_la_foto_no_tenga_personas(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder(['{"fotos": [{"n": 1, "apta": true, "personas": false, "portada": false}], "elegidas": [1]}',
               '{"fotos": [{"n": 1, "apta": true, "personas": true, "portada": true}], "elegidas": [1]}'])
    e = imagen_destacada.elegir(_con_fotos(1), "T", cantidad=1,
                              extra=lambda: [_noticia(9, "https://n.com/9.jpg")])
    assert e.imagen["url"] == "https://n.com/9.jpg" and len(pedidos) == 2
    assert "reglas editoriales vigentes" in pedidos[-1]["user"]


def test_las_reglas_editoriales_no_eliminan_el_credito_requerido(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    responder('{"fotos": [{"n": 1, "apta": true, "personas": false, "portada": true}], "elegidas": [1]}')
    e = imagen_destacada.elegir([_de_banco(1, credito=True)], "T", cantidad=1)
    # Era la única: va de portada como último recurso y conserva su crédito (hubspot.py lo pone en el texto).
    assert e.portada_forzada and e.imagen["atribucion"] and e.imagen["credito"]


def test_el_credito_de_una_portada_que_lo_pide_va_al_final_del_texto():
    nota = {"imagen": {"url": "https://c.org/1.jpg", "atribucion": True,
                       "credito": "Foto: Ana / Wikimedia Commons (CC BY 4.0)"}}
    assert hubspot._cuerpo("<p>Texto.</p>", nota, "es").endswith(
        "Foto de portada: Ana / Wikimedia Commons (CC BY 4.0)</small></p>")
    assert "Cover photo: Ana" in hubspot._cuerpo("<p>Text.</p>", nota, "en")
    assert "Foto de capa: Ana" in hubspot._cuerpo("<p>Texto.</p>", nota, "pt")
    falla = {"imagen": {**nota["imagen"], "copia_fallida": "404"}}       # la portada no sale en el post
    assert hubspot._cuerpo("<p>Texto.</p>", falla, "es") == "<p>Texto.</p>"
    nota["imagen"].pop("atribucion")                                     # sin atribución, nada extra
    assert hubspot._cuerpo("<p>Texto.</p>", nota, "es") == "<p>Texto.</p>"


def test_el_limite_de_la_respuesta_crece_con_la_cantidad_de_fotos(ia_fotos):
    """Con 10 fotos, 1500 tokens fijos se cortaban y el JSON quedaba roto (pasó con la API paga)."""
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder('{"fotos": [{"n": 1, "apta": true, "portada": true}], "elegidas": [1]}')
    imagen_destacada.elegir(_con_fotos(10), "T", cantidad=1)
    assert pedidos[0]["max_tokens"] == 3000


def test_si_ninguna_cumple_las_reglas_de_portada_la_mejor_pasa_a_portada_igual(ia_fotos):
    """Desde el 16/11 estas notas salían sin destacada: ahora va la mejor, con aviso para revisarla."""
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    responder(f'{{"fotos": [{_foto(1, True)}, {_foto(2, True)}, {_foto(3, True)}], "elegidas": [1, 2, 3]}}')
    e = imagen_destacada.elegir(_con_fotos(3), "T")
    assert e.imagen["url"] == "https://n.com/1.jpg" and imagen_destacada.SIN_PORTADA in e.motivo
    assert "Ninguna foto cumplía las reglas de portada" in e.motivo
    assert [i["url"] for i in e.cuerpo] == ["https://n.com/2.jpg", "https://n.com/3.jpg"]


def test_busca_la_portada_sin_personas_en_otras_noticias_del_tema(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder([f'{{"fotos": [{_foto(1, True)}, {_foto(2, True)}, {_foto(3, True)}], "elegidas": [1, 2, 3]}}',
               f'{{"fotos": [{_foto(1, False)}], "elegidas": [1]}}'])
    otra = [_noticia(9, "https://n.com/9.jpg")]
    e = imagen_destacada.elegir(_con_fotos(3), "T", extra=lambda: otra)
    assert len(pedidos) == 2 and e.imagen["url"] == "https://n.com/9.jpg"
    assert [i["url"] for i in e.cuerpo] == ["https://n.com/1.jpg", "https://n.com/2.jpg", "https://n.com/3.jpg"]


def test_la_foto_elegida_a_mano_de_portada_sale_del_texto():
    from afterdrive import historial
    base = mongomock.MongoClient().db
    oid = base.notas_fase2.insert_one({"imagenes_cuerpo": [{"url": "https://n.com/1.jpg"}, {"url": "https://n.com/2.jpg"}],
                                       "fuentes": [{"imagen": "https://n.com/1.jpg", "imagen_apta": True,
                                                    "imagen_personas": True}]}).inserted_id
    historial.cambiar_imagen("notas_fase2", str(oid), "https://n.com/1.jpg", base=base)
    doc = base.notas_fase2.find_one({"_id": oid})
    assert doc["imagen"]["url"] == "https://n.com/1.jpg" and doc["imagenes_cuerpo"] == [{"url": "https://n.com/2.jpg"}]


def test_fotos_usadas_lee_destacadas_y_del_cuerpo_de_notas_recientes():
    from afterdrive.generacion import imagen_destacada
    base = mongomock.MongoClient().db
    base.notas_fase2.insert_many([
        {"generado_en": "2099-01-01T00:00:00+00:00", "imagen": {"url": "https://a.jpg"},
         "imagenes_cuerpo": [{"url": "https://b.jpg"}]},
        {"generado_en": "2000-01-01T00:00:00+00:00", "imagen": {"url": "https://vieja.jpg"}}])
    assert imagen_destacada.fotos_usadas(base=base) == {"https://a.jpg", "https://b.jpg"}


def _de_banco(i, credito):
    from afterdrive.generacion import imagenes_respaldo
    return imagenes_respaldo._foto("garage", f"https://banco/{i}.jpg", "", f"https://banco/{i}", "Wikimedia Commons",
                                   "Foto: Ana / CC BY" if credito else "", credito)


def test_si_solo_falta_la_portada_no_trae_fotos_que_piden_credito_y_se_lo_pide_a_la_ia(ia_fotos):
    # Las fotos de las noticias muestran personas: falta la portada. Las de Commons que piden
    # crédito tampoco sirven, así que ni se le muestran a la IA.
    from afterdrive.generacion import imagen_destacada
    responder, _, pedidos = ia_fotos
    responder([f'{{"fotos": [{_foto(1, True)}, {_foto(2, True)}], "elegidas": [1, 2]}}',
               f'{{"fotos": [{_foto(1, False)}], "elegidas": [1]}}'])
    banco = [_de_banco(1, credito=True), _de_banco(2, credito=False)]
    e = imagen_destacada.elegir(_con_fotos(2), "T", cantidad=2, respaldo=lambda r: banco)
    assert e.imagen["url"] == "https://banco/2.jpg" and [i["url"] for i in e.cuerpo] == ["https://n.com/1.jpg"]
    assert len(pedidos[-1]["imagenes"]) == 1 and "solo falta la PORTADA" in pedidos[-1]["user"]


def test_si_la_ia_elige_una_que_pide_credito_entra_de_portada_una_apta_que_no(ia_fotos):
    from afterdrive.generacion import imagen_destacada
    responder, _, _ = ia_fotos
    responder(f'{{"fotos": [{_foto(1, False)}, {_foto(2, False)}], "elegidas": [1]}}')
    banco = [_de_banco(1, credito=True), _de_banco(2, credito=False)]
    e = imagen_destacada.elegir([], "T", cantidad=1, respaldo=lambda r: banco)
    assert e.imagen["url"] == "https://banco/2.jpg"


def test_pixabay_con_clave_trae_fotos_sin_credito_que_hay_que_descargar(monkeypatch):
    from afterdrive.generacion import imagenes_respaldo
    pedidos = []

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"hits": [{"largeImageURL": "https://pixabay.com/get/abc_1280.jpg", "pageURL": "https://pixabay.com/photos/frenos-1/",
                              "tags": "brake, disc", "user": "Leo"}]}
    monkeypatch.setattr(imagenes_respaldo, "_transporte", {"get": lambda url, **kw: pedidos.append((url, kw)) or Resp()})
    monkeypatch.delenv("PIXABAY_API_KEY", raising=False)
    assert imagenes_respaldo._pixabay("brake disc", 12, 1) == [] and pedidos == []
    monkeypatch.setenv("PIXABAY_API_KEY", "clave")
    fotos = imagenes_respaldo._pixabay("brake disc", 12, 1)
    assert pedidos[0][0] == "https://pixabay.com/api/" and pedidos[0][1]["params"]["key"] == "clave"
    assert pedidos[0][1]["params"]["image_type"] == "photo"
    im = fotos[0].imagen
    assert im["caduca"] is True and "atribucion" not in im and im["banco"] == "Pixabay"
    assert fotos[0].id is None and fotos[0].url == "https://pixabay.com/photos/frenos-1/"


def test_las_fotos_que_caducan_se_guardan_en_la_base_con_url_interna(monkeypatch):
    from afterdrive.generacion import imagenes_respaldo
    from afterdrive.historial import PREFIJO_IMAGEN_SUBIDA
    base = mongomock.MongoClient().db
    monkeypatch.setattr(imagen_web, "descargar", lambda url, max_bytes=None: (JPG, "image/jpeg"))
    pixabay = {"url": "https://pixabay.com/get/abc.jpg", "alt": "frenos", "banco": "Pixabay", "caduca": True}
    noticia = {"url": "https://n.com/1.jpg", "alt": ""}
    imagenes_respaldo.guardar_las_que_caducan([None, pixabay, noticia], base=base)
    assert pixabay["url"].startswith(PREFIJO_IMAGEN_SUBIDA) and pixabay["url_banco"] == "https://pixabay.com/get/abc.jpg"
    assert "caduca" not in pixabay and noticia == {"url": "https://n.com/1.jpg", "alt": ""}
    assert bytes(base.imagenes_subidas.find_one()["contenido"]) == JPG


def test_una_foto_de_banco_ya_usada_no_se_repite_aunque_cambie_su_link():
    from afterdrive.generacion import imagen_destacada
    base = mongomock.MongoClient().db
    base.notas_fase2.insert_one({"generado_en": "2099-01-01T00:00:00+00:00", "imagenes_cuerpo": [
        {"url": "/api/imagenes/abc", "banco": "Pixabay", "origen": {"titulo": "x", "url": "https://pixabay.com/photos/frenos-1/"}}]})
    usadas = imagen_destacada.fotos_usadas(base=base)
    assert "https://pixabay.com/photos/frenos-1/" in usadas
    otra_vez = _de_banco(1, credito=False)
    otra_vez.url = "https://pixabay.com/photos/frenos-1/"   # mismo banco y página, link nuevo
    assert imagen_destacada._vista(otra_vez, usadas)
    assert not imagen_destacada._vista(_con_fotos(1)[0], {"https://n.com/1"})   # una noticia, solo por su foto
