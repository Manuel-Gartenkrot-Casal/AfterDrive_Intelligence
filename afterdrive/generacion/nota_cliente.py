"""
nota_cliente.py — Lo propio de una nota de cliente: sale solo de su carpeta y de su web.

Interfaz:
    material(cliente, entradas_ids=None, col=None) -> [Noticia]   lo que respalda la nota
    leer_web(url) -> Noticia | None                               la página del cliente, como fuente
    piezas(persona, categorias, piezas=None) -> dict              el prompt con la persona comercial
    reglas(cliente, categorias) -> [texto]                        lo que se agrega en "## Para esta nota"
    juzgar(texto, contexto, cliente, categorias, reglas_=(), piezas_=None) -> dict   el juez, más exigente
    problemas_del_juicio(juicio) -> [texto]                       lo que se le pide a la corrección

Una nota de cliente (las de la carpeta y los casos de éxito) no usa noticias,
archivo ni notas del blog: las únicas fuentes son las entradas elegidas de la
carpeta (datos y eventos, carpetas.py) y la página web del cliente (`url` en
`clientes`). Cada una entra con la forma de una Noticia, así la verificación de
cifras y nombres, los enlaces y la corrección de generar_nota_fase2 sirven igual.

Diferencias con el pipeline de noticias:
- Las cinco personas son comerciales; solo cambia un poco el tono.
- No hereda lo pensado para notas de noticias: ni las correcciones, aciertos,
  notas propias de referencia o memoria de temas (generar_nota_fase2.py).
- Los casos de éxito siguen la estructura del blog: el cliente y su contexto,
  el desafío, lo que hizo, los resultados y un cierre breve, sin repetir datos.
  Las otras categorías imitan las notas reales de su categoría.
- No se nombra ninguna empresa ni entidad que no esté en la información del cliente.
- El juez corre dentro del bucle: juez → corrección → juez, hasta MAX_RONDAS.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urldefrag, urljoin, urlparse

from afterdrive import carpetas
from afterdrive.generacion import juez
from afterdrive.generacion.contexto_noticias import ENTERAS_MAX, Noticia, _tope_parejo
from afterdrive.ia import redaccion

MAX_RONDAS = 4          # correcciones pedidas por el juez; después queda la mejor, sin aprobar
CASOS = "casos-de-exito"
WEB_MAX = 20000         # chars de la web del cliente (todas sus páginas) que entran como fuente
WEB_PAGINAS = 3         # páginas internas que se leen además de la guardada
# Las secciones que cuentan quién es la empresa y qué hace.
_PAGINA_UTIL = re.compile(r"nosotros|empresa|qui[eé]nes|historia|about|sobre|servicios|services|servi[cç]os|soluciones", re.I)

PODES_BORRAR = ("En esta corrección podés borrar oraciones, párrafos y secciones enteras: es preferible una nota "
                "más corta. Conservá el título, el enlace de la llamada a la acción y la meta description en cursiva.")

# El tono de cada persona en una nota de cliente: todas son comerciales.
TONOS = {
    "comercial": "Comercial directo: beneficios concretos, verbos en presente, sin exagerar.",
    "analitico": "Comercial con foco en los números: cada beneficio se apoya en una cifra del cliente.",
    "periodistico": "Comercial con forma de crónica: cuenta la historia del cliente en orden, con sus citas.",
    "divulgativo": "Comercial y didáctico: explica en simple qué hizo el cliente y por qué le funcionó.",
    "ejecutivo": "Comercial para quien decide: resultados, retorno y próximos pasos, en pocas palabras.",
}

_ESTRUCTURA_CASO = [
    "Quién es el cliente: trayectoria, qué vende y dónde opera, con sus datos. Decí que es cliente de Alephee.",
    "El desafío o el punto de partida.",
    "Qué hizo, paso a paso. De Alephee, solo lo que conste que hizo para este cliente.",
    "Los resultados, con las cifras del cliente y sus citas textuales si las hay.",
    "Cierre breve: qué sigue para el cliente, solo si consta. Un párrafo corto que no repita cifras.",
]
_ESTRUCTURA_OTRA = [
    "Un gancho con un hecho concreto de la información del cliente.",
    "Qué hace el cliente y cómo lo resuelve, paso a paso.",
    "Los datos y logros del cliente que lo respaldan.",
    "Por qué conviene conocerlo ahora.",
]


# ── Material: carpeta y web ──────────────────────────────────────────────────

def _de_entrada(e: dict) -> Noticia:
    if e.get("tipo") == carpetas.EVENTO:
        titulo = f"Evento: {e.get('nombre', '')}"
        cuerpo = "\n".join(x for x in (f"Fecha: {e.get('fecha', '')}",
                                       f"Lugar: {e['lugar']}" if e.get("lugar") else "",
                                       e.get("descripcion", "")) if x)
    else:
        titulo, cuerpo = e.get("titulo", ""), e.get("contenido", "")
    # Sin url: los datos de la carpeta respaldan la nota pero no van en Fuentes.
    # Los links a fotos que trae (pegados en la carpeta o del formulario) son fotos del cliente.
    fotos = fotos_de_texto(cuerpo)
    return Noticia(id=None, titulo=titulo, cuerpo=cuerpo, fuente="Carpeta del cliente", imagen_buscada=True,
                   entera=True, imagen=fotos[0] if fotos else None, imagenes=fotos or None)


def para_fotos(material_: list[Noticia]) -> list[Noticia]:
    """El material en el orden en que se buscan las fotos: primero las que mandó el cliente."""
    return sorted(material_, key=lambda n: not (n.fuente == "Carpeta del cliente" and n.imagen))


# Lo que se agrega a las reglas de fotos en una nota de cliente.
CRITERIOS_FOTOS = """
Esta nota es sobre un cliente y las fotos salen de su carpeta y de su web. Solo son aptas las que muestran algo
propio del cliente: sus locales, depósitos, oficinas, equipo, flota o los productos que vende. No son aptas:
banners o publicidades con texto encima, logos, íconos, capturas de pantalla, mapas ni fotos genéricas que no
muestran nada del cliente. Para portada preferí locales, depósitos, equipo y flota antes que un producto suelto.
Las fotos de una entrada de la carpeta (no de la web) las mandó el cliente: si son aptas, van primero."""


def _texto_pagina(html: str, url: str) -> str:
    """Todo el texto visible de la página. El extractor de artículos se queda con un
    solo bloque, y en una web de empresa la información está repartida en varios."""
    import trafilatura
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "nav", "header", "footer", "template"]):
        t.decompose()
    visible = " ".join(soup.get_text(" ").split())
    return visible or (json.loads(trafilatura.extract(html, output_format="json", url=url) or "{}").get("text") or "")


def _sitio(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def _bajar_subpagina(url: str, sitio: str) -> str | None:
    """HTML de una página interna. Los links los elige la web del cliente, así que
    cada redirección se revisa: pública y del mismo sitio (sin navegador, que las sigue solo)."""
    import requests

    from afterdrive.ingesta import scraper

    for _ in range(4):
        if _sitio(url) != sitio or not scraper.url_publica(url):
            return None
        try:
            with requests.get(url, timeout=10, headers=scraper._HEADERS, allow_redirects=False, stream=True) as r:
                if r.is_redirect:
                    url = urljoin(url, r.headers["location"])
                    continue
                if not r.ok or "html" not in r.headers.get("content-type", ""):
                    return None
                crudo = r.raw.read(2_000_000, decode_content=True)
                return crudo.decode(r.encoding or "utf-8", errors="replace")
        except Exception:
            return None
    return None


def _paginas_utiles(html: str, url: str) -> list[str]:
    """Los links de la página a "Nosotros", "Servicios" y parecidas, del mismo sitio."""
    from bs4 import BeautifulSoup

    vistas = {url.rstrip("/")}
    salida = []
    for a in BeautifulSoup(html, "lxml").find_all("a", href=True):
        destino = urldefrag(urljoin(url, a["href"]))[0]
        if (_sitio(destino) != _sitio(url) or destino.rstrip("/") in vistas
                or not _PAGINA_UTIL.search(f"{urlparse(destino).path} {a.get_text(' ', strip=True)}")):
            continue
        vistas.add(destino.rstrip("/"))
        salida.append(destino)
    return salida[:WEB_PAGINAS]


# Lo que el navegador ve en la página ya armada: cada <img> y cada fondo con su tamaño real.
_JS_FOTOS = """() => {
  const out = [];
  for (const i of document.images) out.push({url: i.currentSrc || i.src, alt: i.alt || '', w: i.naturalWidth, h: i.naturalHeight});
  for (const e of document.querySelectorAll('*')) {
    const m = /^url\\(["']?(.*?)["']?\\)$/.exec(getComputedStyle(e).backgroundImage);
    if (m) try { out.push({url: new URL(m[1], location.href).href, alt: '', w: e.clientWidth, h: e.clientHeight}); } catch (x) {}
  }
  return out;
}"""
FOTOS_ANCHO_MIN, FOTOS_ALTO_MIN = 400, 250   # menos que esto es un ícono, una miniatura o una franja
FOTOS_ANCHO_PEDIDO = 1200   # muchas webs sirven la foto achicada (?w=400): se pide a este ancho
_TAMANIOS = {"w", "width", "h", "height", "dpr", "q", "fit"}
_FIRMAS = {"s", "sig", "signature", "token", "expires", "x-amz-signature"}   # cambiar la query rompe la firma


def _clave_foto(url: str) -> str:
    """La misma foto con otro tamaño da la misma clave; dos fotos en la misma ruta (/_next/image?url=...), no."""
    from urllib.parse import parse_qsl

    p = urlparse(url)
    resto = sorted((k, v) for k, v in parse_qsl(p.query) if k.lower() not in _TAMANIOS)
    return f"{p.netloc.lower()}{p.path.lower()}?{resto}"


def _horizontal(url: str, ancho: int, alto: int) -> str | None:
    """La foto lista para el blog, que va apaisado: a FOTOS_ANCHO_PEDIDO de ancho si la dirección lo trae
    (?w=, ?width=) y, si el servidor recorta a pedido (fit=crop con ancho y alto), recortada en 16:9.
    None si queda vertical (ancho y alto son los que tenía en la página)."""
    from urllib.parse import parse_qsl, urlencode

    if ancho > 3 * alto:
        return None   # una franja de banner: recortada a 16:9 sale ampliada y borrosa
    p = urlparse(url)
    q = dict(parse_qsl(p.query))
    if {k.lower() for k in q} & _FIRMAS:
        return url if ancho >= alto else None
    w = next((k for k in ("w", "width") if q.get(k, "").isdigit()), None)
    h = next((k for k in ("h", "height") if q.get(k, "").isdigit()), None)
    if w and h and q.get("fit", "").lower() == "crop":
        # El servidor recorta: el mismo encuadre, apaisado (una columna alta en la web sale vertical si no).
        q[w], q[h] = str(FOTOS_ANCHO_PEDIDO), str(FOTOS_ANCHO_PEDIDO * 9 // 16)
    elif ancho < alto:
        return None
    elif w and int(q[w]) < FOTOS_ANCHO_PEDIDO:
        factor = FOTOS_ANCHO_PEDIDO / int(q[w])
        q[w] = str(FOTOS_ANCHO_PEDIDO)
        if h:
            q[h] = str(round(int(q[h]) * factor))
    else:
        return url
    if "dpr" in q:
        q["dpr"] = "1"   # con dpr=2 la foto sale al doble y pasa el tope de la IA que mira las fotos
    return p._replace(query=urlencode(q)).geturl()


def _filtrar_fotos(halladas: list[dict], limite: int) -> list[dict]:
    """Las fotos grandes, apaisadas (o que el servidor recorta así), válidas (https, no logos ni íconos)
    y sin repetir la misma con otro tamaño."""
    from afterdrive.ingesta import imagen_articulo

    vistas, salida = set(), []
    for f in halladas:
        url, ancho, alto = str(f.get("url") or ""), f.get("w") or 0, f.get("h") or 0
        clave = _clave_foto(url)
        if (not imagen_articulo.valida(url) or clave in vistas
                or ancho < FOTOS_ANCHO_MIN or alto < FOTOS_ALTO_MIN):
            continue
        lista = _horizontal(url, ancho, alto)
        if not lista:
            continue
        vistas.add(clave)
        salida.append({"url": lista, "alt": " ".join(str(f.get("alt") or "").split())[:200]})
    return salida[:limite]


# Tienda Nube sirve cada foto en varios tamaños según el final del archivo (-480-0.webp): la página usa
# los chicos; -1024-1024 es el más grande que publica.
_TIENDANUBE = re.compile(r"-\d+-\d+(\.(?:webp|jpe?g|png))$", re.I)


def _grande_tiendanube(url: str) -> str:
    if not (urlparse(url).hostname or "").endswith("mitiendanube.com"):
        return url
    return _TIENDANUBE.sub(r"-1024-1024\1", url)


def _unir_fotos(primeras: list[dict], otras: list[dict]) -> list[dict]:
    vistas = {_clave_foto(f["url"]) for f in primeras}
    return primeras + [f for f in otras if _clave_foto(f["url"]) not in vistas]


def fotos_renderizadas(url: str) -> list[dict]:
    """[{"url", "alt"}] de la web abierta en un navegador (el mismo que usa el scraper), o [] si falla."""
    from afterdrive.ingesta import imagen_articulo, scraper

    halladas: list[dict] = []

    def mirar(page):
        page.mouse.wheel(0, 20000)       # las fotos de más abajo cargan al bajar
        page.wait_for_timeout(2500)
        # ponytail: solo se miran las fotos de la página final; si la web redirige a otro sitio, se descartan todas.
        if _sitio(page.url) == _sitio(url):
            halladas.extend(page.evaluate(_JS_FOTOS))

    try:
        from scrapling.fetchers import StealthyFetcher
        StealthyFetcher.fetch(url, **{**scraper.FETCH_OPTS, "disable_resources": False, "network_idle": True,
                                      "timeout": 45000, "page_action": mirar})
    except Exception as e:
        print(f"  [AVISO] No se pudo abrir la web del cliente en el navegador: {e}", flush=True)
        return []
    return _filtrar_fotos(halladas, imagen_articulo.MAX_IMAGENES * 2)


# Links a fotos que el cliente mandó (en la carpeta o en el formulario): archivos de imagen o de Drive.
_LINK = re.compile(r"https?://[^\s<>\"')\]]+")
_EXT_FOTO = re.compile(r"\.(?:jpe?g|png|webp)$", re.I)
_DRIVE = re.compile(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:[^ ]*&)?id=)([\w-]{20,})")


def fotos_de_texto(texto: str) -> list[dict]:
    """[{"url", "alt"}] de los links a fotos de un texto. Una foto de Drive tiene que estar compartida
    con cualquiera que tenga el link; un link a una carpeta de Drive no se puede abrir y se ignora."""
    from afterdrive.ingesta import imagen_articulo

    salida = []
    for link in _LINK.findall(texto or ""):
        link = link.rstrip(".,;:!?")   # el link pegado al final de una frase
        drive = _DRIVE.search(link)
        url = f"https://drive.google.com/thumbnail?id={drive[1]}&sz=w1600" if drive else link
        if (drive or _EXT_FOTO.search(urlparse(link).path)) and imagen_articulo.valida(url) \
                and url not in {f["url"] for f in salida}:
            salida.append({"url": url, "alt": ""})
    return salida


def leer_web(url: str) -> Noticia | None:
    """El texto de la web del cliente (la página guardada y sus secciones principales)
    y las fotos de la guardada, o None si no se pudo leer (se avisa)."""
    from bs4 import BeautifulSoup

    from afterdrive.ingesta import imagen_articulo, scraper

    if not url or not scraper.url_publica(url):
        print(f"  [AVISO] La web del cliente no es una dirección pública válida: {url!r}", flush=True)
        return None
    html = scraper.descargar(url)
    if not html:
        print(f"  [AVISO] No se pudo leer la web del cliente: {url}", flush=True)
        return None
    soup = BeautifulSoup(html, "lxml")
    titulo = (soup.title.get_text(strip=True) if soup.title else "") or url
    textos = [_texto_pagina(html, url)]
    for pagina in _paginas_utiles(html, url):
        otro = _bajar_subpagina(pagina, _sitio(url))
        if otro:
            textos.append(f"({pagina}) {_texto_pagina(otro, pagina)}")
        else:
            print(f"  [AVISO] No se pudo leer una página de la web del cliente: {pagina}", flush=True)
    print(f"  Web del cliente: {len(textos)} página(s) leídas", flush=True)
    # Cada página con su parte: una portada larga no deja afuera a "Nosotros".
    tope = _tope_parejo([len(t) for t in textos], WEB_MAX)
    if any(len(t) > tope for t in textos):
        print(f"  [AVISO] La web del cliente es muy larga: de cada página entran {tope} caracteres.", flush=True)
    cuerpo = "\n\n".join(t[:tope] for t in textos)
    imagenes = imagen_articulo.extraer_todas(html, url)
    if len(imagenes) < 3:
        # Muchas webs de empresa cargan sus fotos por código: sin abrirla en un navegador solo se ve el logo.
        imagenes = _unir_fotos(imagenes, fotos_renderizadas(url))
    imagenes = [{**f, "url": _grande_tiendanube(f["url"])} for f in imagenes]
    print(f"  Fotos de la web del cliente: {len(imagenes)}", flush=True)
    return Noticia(id=None, titulo=titulo, cuerpo=cuerpo, url=url, fuente="Web del cliente",
                   imagen=imagenes[0] if imagenes else None, imagenes=imagenes, imagen_buscada=True, entera=True)


def material(cliente: dict, entradas_ids: list[str] | None = None, col=None) -> list[Noticia]:
    """Las entradas elegidas de la carpeta (todas si no se eligió ninguna) y la web del cliente, primero la web."""
    # Lo que llegó por el formulario sin autorización de publicar (formulario.py) no entra nunca.
    entradas = [e for e in carpetas.listar(cliente["slug"], col=col) if e.get("autorizado") is not False]
    if entradas_ids:
        pedidas = set(entradas_ids)
        entradas = [e for e in entradas if e["id"] in pedidas]
    fuentes = [_de_entrada(e) for e in entradas]
    # La ficha del cliente (descripción y productos) también es información suya: entra como fuente.
    ficha = "\n".join(x for x in (cliente.get("descripcion") or "",
                                  ", ".join(cliente.get("productos") or [])) if x)
    if ficha:
        fuentes.insert(0, Noticia(id=None, titulo=f"Ficha de {cliente.get('nombre', '')}", cuerpo=ficha,
                                  fuente="Carpeta del cliente", imagen_buscada=True, entera=True))
    web = leer_web(cliente.get("url") or "")
    return ([web] if web else []) + fuentes


def web_de(material_: list[Noticia]) -> list[Noticia]:
    """Lo que va en Fuentes: solo la web del cliente (las entradas no tienen url)."""
    return [n for n in material_ if n.url]


# ── Prompt ───────────────────────────────────────────────────────────────────

def sin_secciones_fijas(cliente: dict | None, categorias: list[str]) -> bool:
    """Los casos de éxito del blog no llevan Implicancias ni Preguntas frecuentes: no se piden ni se exigen."""
    return bool(cliente) and CASOS in categorias


def persona_comercial(persona: str, categorias: list[str]) -> dict:
    base = dict(redaccion.PERSONAS["comercial"])
    base["tarea"] = ("Contá la historia de un cliente de Alephee y mostrá lo que logró. Todo sale de la "
                     "información del cliente.")
    base["estructura"] = list(_ESTRUCTURA_CASO if CASOS in categorias else _ESTRUCTURA_OTRA)
    base["estilo"] = f"{TONOS.get(persona, TONOS['comercial'])} {base['estilo']}"
    return base


def piezas(persona: str, categorias: list[str], piezas_: dict | None = None) -> dict:
    """Las piezas del prompt con la persona elegida reemplazada por su versión comercial."""
    # Una persona desconocida cae en "analitico" (redaccion.persona): se reemplaza esa.
    slug = persona if persona in redaccion.PERSONAS else "analitico"
    return {**(piezas_ or {}), f"persona_{slug}": redaccion.persona_a_markdown(persona_comercial(persona, categorias))}


def url_reunion(categorias: list[str], idioma: str) -> str | None:
    """A dónde lleva la llamada a la acción de un caso de éxito: el formulario para agendar una reunión."""
    return f"https://alephee.com/form-hubspot?lang={idioma}" if CASOS in categorias else None


def reglas(cliente: dict, categorias: list[str]) -> list[str]:
    """Van al final de "## Para esta nota" y mandan sobre las reglas generales."""
    nombre = cliente.get("nombre", "")
    salida = [
        f"- Esta es una nota de cliente sobre **{nombre}**. Lo que el prompt llama \"noticias de contexto\" "
        "es la información del cliente (su carpeta y su web): es la única fuente de hechos. No hay noticias "
        "del mercado; no agregues datos del sector que no estén ahí.",
        f"- {nombre} es cliente de Alephee y es el tema de la nota: acá sí se cuenta su caso. Esto manda "
        "sobre \"Cómo nombrarla\" y \"Casos\" del Enfoque Alephee.",
        f"- Decí en los dos primeros párrafos que {nombre} es cliente de Alephee. Contá qué hizo Alephee por "
        f"{nombre} solo si la información del cliente lo dice. Si no lo dice, no le atribuyas ninguna acción ni "
        "resultado: que algo exista en su web o en el enfoque Alephee no significa que lo haya hecho Alephee.",
        "- No relaciones dos datos que las fuentes dan por separado (un servicio de la web con una cifra de la "
        "carpeta, una cosa como causa de otra): contá cada uno como lo que es.",
        "- No inventes cuándo, por qué ni cómo pasó algo (\"en los últimos años\", \"la empresa decidió\", "
        "\"el primer paso\") si no está escrito.",
        "- No enlaces las cifras ni nombres plataformas o empresas que no estén en la información del cliente.",
        "- Escribí los hechos directamente: nunca \"según la fuente\", \"según la información\" ni \"el caso indica\".",
        "- Si las fuentes dan dos cifras distintas para lo mismo, no uses ninguna de las dos.",
        "- Cada dato va una sola vez: el cierre no resume la nota. Sin comillas si no hay citas textuales en la "
        "información.",
        "- No nombres ninguna empresa, marca, organismo ni entidad que no aparezca en la información del "
        "cliente (además de Alephee y AfterDrive). Si un dato depende de una que no está, no lo uses.",
        "- Tono comercial: la nota muestra lo que el cliente logró. Sin superlativos vacíos ni exclamaciones.",
    ]
    if cliente.get("url"):
        salida.append(f"- Enlazá la web del cliente ({cliente['url']}) la primera vez que lo nombres.")
    salida.append("- La extensión pedida es un máximo, no un mínimo: con poca información, una nota corta. No "
                  "expliques cómo se comportan los comercios ni por qué pasaba algo, y no agregues secciones de "
                  "consejos o de qué significa para el lector: la única invitación es la llamada a la acción.")
    if CASOS in categorias:
        salida.append("- Formato de caso de éxito: seguí la estructura de la persona. Sin secciones de "
                      "implicancias ni de preguntas frecuentes.")
    salida.append("- Si la información del cliente es poca, escribí una nota más corta: nunca rellenes con "
                  "generalidades del sector.")
    return salida


# ── Juez ─────────────────────────────────────────────────────────────────────

_JUEZ_CLIENTE = """
## Esta es una nota de cliente: sé mucho más exigente
Las "noticias de contexto" son la información del cliente {nombre} (su carpeta y su web): la única fuente.
Está confirmado que {nombre} es cliente de Alephee: no lo marques como dato sin respaldo. Lo que Alephee
hizo para el cliente en concreto sí tiene que salir de su información: el enfoque Alephee describe qué
ofrece, no prueba que lo haya hecho para este cliente.
Los criterios "Ángulo" y "Utilidad" para distribuidores no aplican acá.
Pasa solo si cumple TODO esto; ante cualquier duda, no pasa:
- Dice en los dos primeros párrafos que {nombre} es cliente de Alephee.
- No le atribuye a Alephee nada que la información del cliente no diga que hizo para él.
- No relaciona datos que las fuentes dan por separado, ni inventa cuándo, por qué o cómo pasó algo.
- No usa cifras que las fuentes contradicen entre sí.
- Cada dato aparece una sola vez (el título y la bajada pueden anticiparlo) y el cierre no resume la nota.
- No tiene secciones de consejos ni de qué significa para el lector.
La última línea en cursiva es la meta description: es obligatoria y no cuenta como repetición ni como resumen.
- No dice "según la fuente", "según la información" ni "el caso indica".
- Cada cifra, fecha, cita, producto y logro está en la información del cliente. Uno solo que no esté = no pasa.
- No nombra ninguna empresa, marca, organismo ni entidad que no esté en la información del cliente
  (Alephee y AfterDrive sí). Una sola = no pasa.
- Tono comercial sin exagerar: sin superlativos vacíos, sin frases de folleto, sin relleno.
- Es concreta: cada sección aporta datos del cliente, no generalidades del sector.
{formato}- Le pondrías 4 o 5: si le pondrías 3 o menos, no pasa.
En "motivos" escribí cada cosa a corregir como una instrucción concreta (qué cambiar y dónde).
En la checklist de Alephee, respondé null en "informa_primero", "mencion_con_motivo" y "beneficio_concreto":
acá alcanza con decir que es cliente si no consta qué hizo Alephee.
"""
_FORMATO_CASO = ("- Estructura de caso de éxito: el cliente, el desafío, lo que hizo, los resultados y un cierre "
                 "breve que invita a agendar una reunión.\n")


def juzgar(texto: str, contexto: str, cliente: dict, categorias: list[str], reglas_=(), piezas_=None) -> dict:
    extra = _JUEZ_CLIENTE.format(nombre=cliente.get("nombre", ""),
                                 formato=_FORMATO_CASO if CASOS in categorias else "")
    # El editor ve lo mismo que el redactor: todo, más los encabezados de cada fuente.
    juicio = juez.juzgar(texto, contexto, reglas_, piezas=piezas_, estricto=True, extra_system=extra,
                         max_contexto=ENTERAS_MAX + 8000)
    # Más exigente que el pipeline de noticias: sin calificación 4 no pasa, diga lo que diga.
    if not juicio.get("error") and juicio.get("pasa") and juicio.get("calificacion", 0) < 4:
        juicio = {**juicio, "pasa": False,
                  "motivos": juicio["motivos"] or [f"calificación {juicio['calificacion']}/5: falta para un caso publicable"]}
    return juicio


def problemas_del_juicio(juicio: dict) -> list[str]:
    """Lo que se le pide al modelo de corrección después de un juicio que no pasó."""
    motivos = list(juicio.get("motivos") or [])
    motivos += juez.fallas_alephee(juicio)
    if not motivos and juicio.get("comentario"):
        motivos.append(juicio["comentario"])
    motivos = motivos or ["el editor no la aprobó: hacela más concreta y fiel a la información del cliente"]
    # El corrector por defecto no toca la estructura: acá lo que sobra se tiene que poder borrar.
    return [PODES_BORRAR, *motivos]
