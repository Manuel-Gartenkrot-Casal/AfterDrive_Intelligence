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
- Los casos de éxito siguen la estructura del blog: el cliente y su contexto,
  el desafío, lo que hizo con Alephee, los resultados y, cerca del final, un
  párrafo corto por cada dato relevante. Las otras categorías imitan las notas
  reales de su categoría (las referencias de estilo de siempre).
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

# El tono de cada persona en una nota de cliente: todas son comerciales.
TONOS = {
    "comercial": "Comercial directo: beneficios concretos, verbos en presente, sin exagerar.",
    "analitico": "Comercial con foco en los números: cada beneficio se apoya en una cifra del cliente.",
    "periodistico": "Comercial con forma de crónica: cuenta la historia del cliente en orden, con sus citas.",
    "divulgativo": "Comercial y didáctico: explica en simple qué hizo el cliente y por qué le funcionó.",
    "ejecutivo": "Comercial para quien decide: resultados, retorno y próximos pasos, en pocas palabras.",
}

_ESTRUCTURA_CASO = [
    "Quién es el cliente: trayectoria, qué vende y dónde opera, con sus datos.",
    "El desafío o el punto de partida que lo llevó a cambiar.",
    "Qué hizo con Alephee: las soluciones concretas, paso a paso.",
    "Los resultados, con las cifras del cliente y sus citas textuales si las hay.",
    "Cerca del final, un párrafo corto por cada dato relevante (una cifra, un logro, un plan): "
    "cada uno solo, de una a tres oraciones, sin juntarlos en una lista.",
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
    return Noticia(id=None, titulo=titulo, cuerpo=cuerpo, fuente="Carpeta del cliente", imagen_buscada=True, entera=True)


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


def reglas(cliente: dict, categorias: list[str]) -> list[str]:
    """Van al final de "## Para esta nota" y mandan sobre las reglas generales."""
    nombre = cliente.get("nombre", "")
    salida = [
        f"- Esta es una nota de cliente sobre **{nombre}**. Lo que el prompt llama \"noticias de contexto\" "
        "es la información del cliente (su carpeta y su web): es la única fuente de hechos. No hay noticias "
        "del mercado; no agregues datos del sector que no estén ahí.",
        f"- {nombre} es cliente de Alephee y es el tema de la nota: acá sí se cuenta su caso. Lo que se dice "
        "de Alephee sale del enfoque Alephee o de la información del cliente.",
        "- No nombres ninguna empresa, marca, organismo ni entidad que no aparezca en la información del "
        "cliente (además de Alephee y AfterDrive). Si un dato depende de una que no está, no lo uses.",
        "- Tono comercial: la nota muestra lo que el cliente logró. Sin superlativos vacíos ni exclamaciones.",
    ]
    if cliente.get("url"):
        salida.append(f"- Enlazá la web del cliente ({cliente['url']}) la primera vez que lo nombres.")
    if CASOS in categorias:
        salida.append("- Formato de caso de éxito: seguí la estructura de la persona y, cerca del final, un "
                      "párrafo corto por cada dato relevante, cada uno solo. Sin secciones de implicancias ni de "
                      "preguntas frecuentes.")
    salida.append("- Si la información del cliente es poca, escribí una nota más corta: nunca rellenes con "
                  "generalidades del sector.")
    return salida


# ── Juez ─────────────────────────────────────────────────────────────────────

_JUEZ_CLIENTE = """
## Esta es una nota de cliente: sé mucho más exigente
Las "noticias de contexto" son la información del cliente {nombre} (su carpeta y su web): la única fuente.
Está confirmado que {nombre} es cliente de Alephee: no lo marques como dato sin respaldo. Lo que Alephee
hizo para el cliente en concreto sí tiene que salir de su información o del enfoque Alephee.
Pasa solo si cumple TODO esto; ante cualquier duda, no pasa:
- Cada cifra, fecha, cita, producto y logro está en la información del cliente. Uno solo que no esté = no pasa.
- No nombra ninguna empresa, marca, organismo ni entidad que no esté en la información del cliente
  (Alephee y AfterDrive sí). Una sola = no pasa.
- Tono comercial sin exagerar: sin superlativos vacíos, sin frases de folleto, sin relleno.
- Es concreta: cada sección aporta datos del cliente, no generalidades del sector.
{formato}- Le pondrías 4 o 5: si le pondrías 3 o menos, no pasa.
En "motivos" escribí cada cosa a corregir como una instrucción concreta (qué cambiar y dónde).
En la checklist de Alephee, respondé null en "informa_primero": acá el cliente y Alephee son el tema.
"""
_FORMATO_CASO = ("- Estructura de caso de éxito: el cliente, el desafío, lo que hizo con Alephee, los resultados y, "
                 "cerca del final, un párrafo corto por cada dato relevante.\n")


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
    return motivos or ["el editor no la aprobó: hacela más concreta y fiel a la información del cliente"]
