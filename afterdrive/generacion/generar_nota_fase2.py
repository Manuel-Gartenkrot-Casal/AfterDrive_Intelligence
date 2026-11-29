"""
generar_nota_fase2.py — Generador de notas estilo AfterDrive by Alephee.

Recorrido de una nota:
  1. Noticias de contexto: las noticias scrapeadas más útiles para el pedido
     (contexto_noticias), con su ficha. Son la única fuente de cifras,
     empresas y casos. Las usadas hace poco quedan para el final.
  2. Referencias de estilo: notas reales del blog (afterdrive_ejemplos) y
     notas propias que el equipo calificó alto. Aparte, las notas de AfterDrive
     by Alephee más parecidas al tema (notas_blog.py), para que la nota las
     cite como propias y las enlace donde encajen.
  3. Calibración (calibracion.py): correcciones de rechazos, calificaciones y
     ediciones; aciertos; umbral del evaluador.
  4. Plan (plan.py): ángulo, título, palabra clave y secciones, sin repetir el
     ángulo de las notas recientes.
  5. Prompt: system de redaccion.py (persona + región + secciones fijas + SEO)
     ajustado al proveedor activo + pedido con noticias, referencias y plan.
  6. Redacción y revisión de cada versión: saneo (saneo.py), enlaces
     inventados afuera y datos contra las noticias (verificacion.py), estilo y
     SEO (calidad.py), evaluación con IA y parecido con notas recientes. Un
     problema grave se arregla una vez con el modelo de corrección
     (correccion.py, barato); solo una nota repetida se reescribe de cero.
     Queda la mejor versión.
  7. El largo (corto, medio, largo) se elige en Crear nota.
  8. Lo que gastó la API paga en esta nota queda en `costo`. La imagen
     destacada es una foto de las noticias usadas (la guardó el scraper),
     elegidas con IA contra el tema de la nota: la destacada y 4 para el cuerpo (imagen_destacada.py).
     Si las noticias no alcanzan, se completan con bancos de imágenes (imagenes_respaldo.py).
  9. Sección de fuentes con las noticias usadas, y todo lo revisado se guarda
     con la nota para mostrarlo al revisarla.

Uso:
    python -m afterdrive.generacion.generar_nota_fase2 \\
        --categorias autopartes marketplaces \\
        --clientes cliente_a cliente_b \\
        --puntapie https://alephee.com/landing \\
        --persona comercial
"""

import argparse
import datetime
import os
import sys
from dataclasses import dataclass, field

from afterdrive import calibracion, clientes, config_store
from afterdrive.db import ESTADO_APROBADA, ESTADO_BORRADOR, ESTADO_PUBLICADO, db, registrar_nota_descartada
from afterdrive.generacion import (
    calidad,
    contexto_noticias,
    correccion,
    critica,
    epigrafes,
    filtros,
    imagen_destacada,
    imagenes_respaldo,
    juez,
    nota_cliente,
    notas_blog,
    plan,
    verificacion,
)
from afterdrive.generacion.regiones import REGION_SLUGS, REGIONES
from afterdrive.generacion.scraper_afterdrive import CATEGORIAS, get_ejemplos_por_tags
from afterdrive.ia import consumo, llm, redaccion
from afterdrive.ia.saneo import sanear

col_notas_fase2 = db["notas_fase2"]
col_clientes = db["clientes"]

EJEMPLOS_POR_CATEGORIA = 2
NOTICIAS_POR_NOTA = 5
ARCHIVO_POR_NOTA = 2      # noticias de más de 90 días parecidas al tema, para dar perspectiva


def _recortar_parrafos(texto: str, limite: int) -> str:
    """Corta en el último párrafo completo que entra, para no imitar notas truncadas."""
    texto = (texto or "").strip()
    if len(texto) <= limite:
        return texto
    corte = texto.rfind("\n", 0, limite)
    return texto[:corte].rstrip() if corte > limite * 0.5 else texto[:limite].rstrip() + "..."


def _formatear_ejemplos(ejemplos: list[dict], chars: int) -> str:
    bloques = []
    for i, ej in enumerate(ejemplos, 1):
        bloques.append(
            f"--- Referencia {i} ---\n"
            f"# {ej.get('titulo', '')}\n"
            f"{_recortar_parrafos(ej.get('cuerpo', ''), chars)}"
        )
    return "\n\n".join(bloques)


def _formatear_clientes(clientes: list[dict]) -> str:
    lines = []
    for c in clientes:
        linea = f"- {c.get('nombre', '')}"
        if c.get("descripcion"):
            linea += f": {c['descripcion']}"
        if c.get("productos"):
            linea += f" | Productos/servicios: {', '.join(c['productos'])}"
        lines.append(linea)
    return "\n".join(lines)


def _build_system_prompt(
    categorias: list[str],
    clientes: list[dict],
    puntapie_url: str | None,
    persona: str,
    regiones: list[str] | None = None,
    ajustes: "llm.Redaccion | None" = None,
    largo: str | None = None,
    prohibidos: list[dict] | None = None,
    piezas: dict | None = None,
    idioma: str | None = None,
    cliente: dict | None = None,
) -> str:
    ajustes = ajustes or llm.Redaccion()
    base = redaccion.system_prompt(
        persona,
        region=regiones,
        compacto=ajustes.compacto,
        # En una nota de cliente el largo es un tope: un mínimo empujaba a rellenar.
        extension=(f"como máximo la de \"{redaccion.extension(largo)}\", sin mínimo" if cliente
                   else redaccion.extension(largo)),
        puntapie_url=puntapie_url,
        idioma=idioma or redaccion.idioma_principal(),
        piezas=piezas,
        secciones_fijas=not nota_cliente.sin_secciones_fijas(cliente, categorias),
    )
    extra = []
    if regiones:
        nombres = [REGIONES.get(s, s) for s in regiones]
        extra.append(
            f"- Región: {', '.join(nombres)}. Contextualizá la nota en ese mercado; datos de otras "
            "regiones solo como comparación puntual."
        )
    if categorias:
        nombres = [CATEGORIAS.get(s, s) for s in categorias]
        extra.append(
            f"- Categorías: {', '.join(nombres)}. La nota tiene que encuadrarse en ellas, respetando la "
            "estructura de secciones de arriba."
        )
    if cliente:
        # Nota de cliente (nota_cliente.py): sus reglas mandan sobre las generales.
        extra += nota_cliente.reglas(cliente, categorias)
    elif clientes:
        extra.append(
            "- Clientes a mencionar como casos o ejemplos del sector, con contexto real y sin tono "
            f"publicitario:\n{_formatear_clientes(clientes)}"
        )
    else:
        extra.append("- No menciones clientes específicos de Alephee.")
    # Lo que piden los filtros (empresas que no se nombran, privacidad…): ver generacion/filtros.py.
    extra += filtros.reglas(filtros.Contexto(prohibidos or [], piezas))
    prompt = base + "\n\n## Para esta nota\n" + "\n".join(extra)
    # La indicación propia del modelo va al final: es lo último que lee.
    return prompt + ("\n\n" + ajustes.directiva if ajustes.directiva else "")


def _build_user_prompt(
    noticias: list,
    ejemplos: list[dict],
    categorias: list[str],
    tema: str | None,
    ajustes: "llm.Redaccion | None" = None,
    evitar: list[str] | None = None,
    plan_nota: dict | None = None,
    aciertos: list[str] | None = None,
    propios: list[dict] | None = None,
    blog: list | None = None,
    indicaciones: str | None = None,
    archivo: list | None = None,
) -> str:
    ajustes = ajustes or llm.Redaccion()
    partes = []
    if noticias:
        partes.append(
            "## Noticias de contexto\n"
            "Son la única fuente de hechos concretos para esta nota (cifras, empresas, casos, citas).\n\n"
            + contexto_noticias.formatear(noticias, max_chars=3500 if ajustes.compacto else 7000,
                                          completa=not ajustes.compacto)
        )
    else:
        partes.append(
            "## Noticias de contexto\n"
            "No hay noticias recientes para este tema. Escribí un análisis sin cifras, empresas ni "
            "casos concretos: explicá el tema con criterio de negocio."
        )
    if archivo:
        partes.append(_bloque_archivo(archivo, ajustes.compacto))
    if ejemplos:
        partes.append(
            "## Notas publicadas de referencia\n"
            "Imitá su tono, estructura y profundidad. No copies su contenido ni sus datos.\n\n"
            + _formatear_ejemplos(ejemplos, ajustes.chars_ejemplo)
        )
    if propios:
        partes.append(
            "## Notas propias que el equipo calificó alto\n"
            "Tomalas como referencia de lo que funciona. No copies su tema ni sus datos.\n\n"
            + _formatear_ejemplos([{"titulo": p["titulo"], "cuerpo": p["cuerpo"]} for p in propios],
                                  ajustes.chars_ejemplo)
        )
    if blog:
        partes.append(notas_blog.formatear(blog, compacto=ajustes.compacto))
    if evitar:
        partes.append(
            "## Correcciones de notas anteriores\n"
            "El equipo marcó estos problemas en notas anteriores (rechazos, calificaciones y ediciones). "
            "No los repitas:\n" + "\n".join(f"- {m}" for m in evitar)
        )
    if aciertos:
        partes.append("## Lo que el equipo valoró en notas anteriores\n" + "\n".join(f"- {m}" for m in aciertos))
    if plan_nota:
        partes.append(plan.formatear(plan_nota))
    partes.append("## Pedido\n" + _pedido(categorias, tema, indicaciones))
    return "\n\n".join(partes)


INDICACIONES_MAX = 2000


def _bloque_archivo(archivo: list, compacto: bool = False) -> str:
    """Las noticias viejas parecidas al tema, con su fecha, y cómo usarlas sin inventar la evolución."""
    return (
        "## Archivo: noticias anteriores\n"
        "Noticias de hace más de tres meses sobre temas parecidos. Sirven para dar perspectiva "
        "(\"hace un año…\", \"pasó de X a Y\"); el hecho principal de la nota sale de las noticias de contexto.\n"
        "- Compará cifras en el tiempo solo cuando tengas las dos puntas: la de antes acá y la de ahora en "
        "las noticias de contexto. No inventes valores intermedios ni digas que algo creció o cayó de forma "
        "sostenida si no hay datos en el medio.\n"
        "- Decí de cuándo es cada dato viejo (el mes y el año, o \"hace un año\") y enlazá la noticia como "
        "a las de contexto.\n"
        "- Si no aportan al tema, no las uses.\n\n"
        + contexto_noticias.formatear_archivo(archivo, max_chars=1200 if compacto else 2500)
    )


def _contexto(noticias: list, archivo: list, max_chars: int = 7000, completa: bool = True) -> str:
    """Todo lo que respalda datos: las noticias de contexto y, si hay, las del archivo."""
    texto = contexto_noticias.formatear(noticias, max_chars=max_chars, completa=completa)
    if archivo:
        texto += "\n\n## Archivo (noticias anteriores)\n" + contexto_noticias.formatear_archivo(archivo)
    return texto


def _historia(archivo: list, usadas_ids: set) -> dict:
    """Lo que se guarda en la nota sobre el archivo: qué se ofreció, qué se usó y de cuándo era."""
    articulos = [{
        "titulo": n.titulo, "url": n.url,
        "fecha": n.fecha.date().isoformat() if n.fecha else None,
        "antiguedad_dias": n.antiguedad_dias,
        "parecido": round(n.puntaje, 3),
        "usado": id(n) in usadas_ids,
        "ya_usado_en_otra_nota": bool(n.usada),
    } for n in archivo]
    usados = [a["antiguedad_dias"] for a in articulos if a["usado"] and a["antiguedad_dias"] is not None]
    return {
        "articulos": articulos,
        "usados": sum(a["usado"] for a in articulos),
        "antiguedad_media_dias": round(sum(usados) / len(usados)) if usados else None,
    }


def _pedido(categorias: list[str], tema: str | None, indicaciones: str | None = None) -> str:
    """El pedido de la nota. Las indicaciones son lo que se escribió en la caja de Crear nota."""
    if tema:
        pedido = f"Escribí la nota sobre este tema: {tema}."
    elif categorias:
        pedido = f"Escribí la nota sobre {', '.join(CATEGORIAS.get(s, s) for s in categorias).lower()}."
    else:
        pedido = "Escribí la nota."
    indicaciones = (indicaciones or "").strip()[:INDICACIONES_MAX]
    if indicaciones:
        # Mandan sobre el enfoque y el tono, nunca sobre la regla de datos: si piden
        # una cifra o un caso que no está en las noticias, no se inventa.
        pedido += ("\n\nIndicaciones del equipo para esta nota (seguilas, salvo que pidan datos que no están "
                   f"en las noticias: eso no se inventa nunca):\n{indicaciones}")
    return pedido


def _fotos_de_otras_notas() -> set[str]:
    """Fotos ya usadas en notas recientes. Si Mongo falla, la nota sale igual (puede repetir foto)."""
    try:
        return imagen_destacada.fotos_usadas()
    except Exception as e:
        print(f"  [AVISO] No se pudieron leer las fotos de otras notas: {e}", flush=True)
        return set()


def _consulta(categorias: list[str], tema: str | None, regiones: list[str]) -> str:
    """Texto con el que se buscan las noticias de contexto."""
    base = tema or ", ".join(CATEGORIAS.get(s, s) for s in categorias)
    region = " ".join(REGIONES.get(s, s) for s in regiones)
    return f"{base} {region} autopartes aftermarket".strip()


# Lineamientos que, si fallan, justifican reescribir la nota una vez. Los demás
# (negritas, vocabulario…) se informan pero no gastan otra llamada al modelo.
CRITICOS = ("sin_alucinaciones", "sin_paywall", "no_repetitivo", "estructura_correcta")
MAX_INTENTOS = 2


PARECIDO_MAX = 0.85


def parecido_maximo() -> float:
    """Similitud (coseno) a partir de la cual una nota repite a una reciente.

    0.85: con 0.93 salían notas casi iguales a otras (mismo tema y ángulo con
    otras palabras). Más bajo es más exigente: más notas se reescriben."""
    try:
        return float(os.getenv("NOTA_PARECIDO_MAX", str(PARECIDO_MAX)))
    except ValueError:
        return PARECIDO_MAX


def fallas_criticas(evaluacion: dict | None) -> list[str]:
    """Lineamientos críticos que la evaluación marcó en falso. Sin evaluación: ninguno."""
    lineamientos = (evaluacion or {}).get("lineamientos") or {}
    return [k for k in CRITICOS if lineamientos.get(k) is False]


def puntaje(evaluacion: dict | None) -> int:
    """Cuántos lineamientos cumple la nota (0 a 9)."""
    return sum(1 for v in ((evaluacion or {}).get("lineamientos") or {}).values() if v is True)


_MOTIVOS_EVALUADOR = {
    "sin_alucinaciones": "inventaba datos, conceptos o casos que no están en las noticias",
    "sin_paywall": "incluía frases de suscripción o paywall",
    "no_repetitivo": "repetía información entre secciones",
    "estructura_correcta": "no tenía secciones (##) bien definidas",
}


def _pedido_de_correccion(problemas: list[str]) -> str:
    return (
        "\n\nIMPORTANTE: una versión anterior de esta nota fue rechazada por esto:\n"
        + "\n".join(f"- {p}" for p in problemas)
        + "\nEscribila de nuevo corrigiendo todo eso."
    )


def _redactar(system: str, user_msg: str, ajustes) -> tuple[str | None, str, str]:
    """(nota saneada, "", crudo) o (None, motivo, crudo). Lanza ErrorLLM si el proveedor falla."""
    crudo = llm.completar(system, user_msg, temperature=ajustes.temperatura, max_tokens=ajustes.max_tokens, stream=True,
                          tarea="redaccion")
    saneo = sanear(crudo)
    if not saneo.ok:
        return None, saneo.motivo, crudo
    return saneo.texto, "", crudo


def _calibracion(persona: str) -> calibracion.Calibracion:
    """Lo aprendido de calificaciones, rechazos y ediciones. Si Mongo falla, la nota se escribe igual."""
    return calibracion.contexto(persona)


def _coseno(a, b) -> float:
    return contexto_noticias._coseno(a, b)


MEMORIA_NOTAS = 50         # notas recientes cuyos ángulos y palabras clave no se repiten
TITULOS_AL_PLAN = 15       # de esas, cuántos títulos van al plan
TRATADAS_MAX = 40          # aprobadas o publicadas que se recuerdan como temas ya tratados


def _resumen_nota(d: dict) -> dict:
    plan_nota = d.get("plan") if isinstance(d.get("plan"), dict) else {}
    return {"titulo": calibracion._titulo(d.get("contenido", "")), "embedding": d.get("embedding"),
            "embedding_modelo": d.get("embedding_modelo"), "estado": d.get("estado"),
            "angulo": " ".join(str(plan_nota.get("angulo") or "").split())[:160],
            "palabra_clave": " ".join(str(plan_nota.get("palabra_clave") or "").split())[:80]}


_CAMPOS_MEMORIA = {"contenido": 1, "embedding": 1, "embedding_modelo": 1, "estado": 1,
                   "plan.angulo": 1, "plan.palabra_clave": 1}


def _recientes(limite: int = MEMORIA_NOTAS) -> list[dict]:
    """Las últimas notas: sus títulos, ángulos y palabras clave van al plan, y sus vectores
    detectan repeticiones."""
    try:
        docs = list(col_notas_fase2.find({}, _CAMPOS_MEMORIA).sort("generado_en", -1).limit(limite))
    except Exception as e:
        print(f"  [AVISO] No se pudieron leer las notas recientes: {e}", flush=True)
        return []
    return [_resumen_nota(d) for d in docs]


def _tratadas(limite: int = TRATADAS_MAX) -> list[dict]:
    """Las aprobadas o publicadas más recientes: temas que el blog ya cubrió (o está por cubrir)."""
    estados = (ESTADO_APROBADA, ESTADO_PUBLICADO)
    try:
        docs = list(col_notas_fase2.find({"estado": {"$in": list(estados)}}, _CAMPOS_MEMORIA)
                    .sort("generado_en", -1).limit(limite))
    except Exception as e:
        print(f"  [AVISO] No se pudieron leer las notas aprobadas: {e}", flush=True)
        return []
    return [_resumen_nota(d) for d in docs if d.get("estado") in estados]


@dataclass
class Memoria:
    """Lo que la nota nueva tiene que evitar repetir."""
    titulos: list[str] = field(default_factory=list)          # las últimas notas
    angulos: list[str] = field(default_factory=list)          # de las últimas MEMORIA_NOTAS
    palabras_clave: list[str] = field(default_factory=list)   # de las últimas MEMORIA_NOTAS
    tratados: list[str] = field(default_factory=list)         # aprobadas o publicadas: "título (ángulo)"


def _unicos(valores) -> list[str]:
    vistos, salida = set(), []
    for v in valores:
        clave = v.lower()
        if v and clave not in vistos:
            vistos.add(clave)
            salida.append(v)
    return salida


def memoria(recientes: list[dict], tratadas: list[dict]) -> Memoria:
    titulos = _unicos(r["titulo"] for r in recientes[:TITULOS_AL_PLAN])
    ya = {t.lower() for t in titulos}
    return Memoria(
        titulos=titulos,
        angulos=_unicos(r["angulo"] for r in recientes),
        palabras_clave=_unicos(r["palabra_clave"] for r in recientes),
        tratados=_unicos(f"{t['titulo']} ({t['angulo']})" if t["angulo"] else t["titulo"]
                         for t in tratadas if t["titulo"] and t["titulo"].lower() not in ya),
    )


def _parecida(emb, modelo: str, recientes: list[dict]) -> dict | None:
    """La nota reciente más parecida, si supera parecido_maximo()."""
    if not emb:
        return None
    mejor = None
    for r in recientes:
        if r.get("embedding") and r.get("embedding_modelo") in (modelo, None):
            sim = _coseno(emb, r["embedding"])
            if sim >= parecido_maximo() and (mejor is None or sim > mejor["similitud"]):
                mejor = {"titulo": r["titulo"], "similitud": round(sim, 3)}
    return mejor


@dataclass
class _Version:
    """Una versión escrita de la nota y todo lo que se revisó de ella."""
    texto: str
    evaluacion: dict | None
    verificacion: verificacion.Verificacion
    revision: calidad.Revision
    enlaces_quitados: list[str]
    embedding: list | None
    parecida: dict | None
    problemas: list[str] = field(default_factory=list)   # graves: justifican reescribir
    codigos: list[str] = field(default_factory=list)

    @property
    def orden(self) -> tuple:
        """Menos problemas graves primero; a igualdad, más lineamientos cumplidos."""
        return (len(self.codigos), -puntaje(self.evaluacion))


def _revisar(texto: str, noticias: list, extra: str, voz, compacto: bool, palabra_clave: str,
             permitidas: tuple, recientes: list[dict], umbral: int | None,
             prohibidos: list[dict] | None = None, sin_fijas: bool = False) -> _Version:
    from afterdrive.ia.lm_studio import evaluar_lineamientos

    texto, quitados = verificacion.sanear_enlaces(texto, noticias, permitidas, DOMINIOS_PROPIOS)
    if quitados:
        print(f"  [AVISO] Se quitaron {len(quitados)} enlace(s) a URLs que no salen de las noticias.", flush=True)
    print("  Verificando los datos contra las noticias...", flush=True)
    v = verificacion.verificar(texto, noticias, extra=extra)
    revision = calidad.revisar(texto, voz, faq=not compacto and not sin_fijas, palabra_clave=palabra_clave,
                               implicancias=not sin_fijas)
    print("  Evaluando calidad...", flush=True)
    evaluacion = evaluar_lineamientos(texto)
    if evaluacion.get("error"):
        evaluacion = None
    modelo_emb = llm.modelo_embeddings()
    emb = llm.embeber([texto])[0]
    parecida = _parecida(emb, modelo_emb, recientes)

    version = _Version(texto, evaluacion, v, revision, quitados, emb, parecida)
    for f in fallas_criticas(evaluacion):
        version.codigos.append(f)
        version.problemas.append(_MOTIVOS_EVALUADOR.get(f, f))
    if v.grave:
        version.codigos.append("datos_sin_respaldo")
        version.problemas.append(verificacion.pedido_de_correccion(v))
    for h in revision.graves:
        version.codigos.append(h.codigo)
        version.problemas.append(h.detalle)
    if parecida:
        version.codigos.append("repetida")
        version.problemas.append(f"se parecía demasiado a una nota reciente (\"{parecida['titulo']}\"): "
                                 "elegí otro ángulo y otro hecho central")
    for codigo, pedido in filtros.problemas(filtros.revisar(texto, filtros.Contexto(prohibidos or []))):
        version.codigos.append(codigo)
        version.problemas.append(pedido)
    if umbral is not None and evaluacion is not None and puntaje(evaluacion) < umbral:
        version.codigos.append("puntaje_bajo")
        version.problemas.append(f"cumplía {puntaje(evaluacion)} de 9 lineamientos; el equipo pide al menos {umbral}")
    return version


# Dominios a los que una nota siempre puede enlazar (la casa).
DOMINIOS_PROPIOS = ("alephee.com",)


def _prompts_juego() -> str:
    try:
        from afterdrive import prompts_ia
        return prompts_ia.juego()
    except Exception:
        return "actuales"


def generar_nota(
    categorias: list[str],
    clientes_ids: list[str] | None = None,
    puntapie_url: str | None = None,
    persona: str = "comercial",
    tema: str | None = None,
    regiones: list[str] | None = None,
    largo: str = redaccion.LARGO_DEFAULT,
    indicaciones: str | None = None,
    cliente_solo: str | None = None,
    entradas: list[str] | None = None,
) -> dict:
    """Genera, revisa y guarda una Nota. Lo que gasta la API paga queda en la nota (costo).

    `indicaciones`: texto libre de la caja de Crear nota (enfoque, tono, qué destacar).
    Sin `tema`, usa el primero de la lista de temas (config_store.get_temas) y lo descarta si la nota se guarda.
    `cliente_solo`: slug de un cliente: la nota sale solo de su carpeta (`entradas`: ids elegidos, o todas)
    y de su web, sin noticias (nota_cliente.py). No toma temas de la lista.
    """
    de_lista = None
    if not (tema or "").strip() and not cliente_solo:
        temas = config_store.get_temas()
        if temas:
            tema = de_lista = temas[0]
            print(f"  Tema de la lista: {tema} (quedan {len(temas) - 1} después de esta)", flush=True)
    with consumo.medir() as costo:
        resultado = _generar_nota(categorias, clientes_ids, puntapie_url, persona, tema, regiones, largo, costo,
                                  indicaciones, cliente_solo, entradas)
    if de_lista and resultado.get("success"):
        try:
            config_store.descartar_tema(de_lista)
        except Exception as e:   # la nota ya está guardada: no la marca como fallida
            print(f"  [AVISO] No se pudo sacar el tema de la lista: {e}", flush=True)
    if costo.llamadas:
        detalle = ", ".join(f"{k} {v:.3f}" for k, v in sorted(costo.por_tarea.items(), key=lambda t: -t[1]))
        print(f"  [COSTO] Esta nota: USD {costo.total:.3f} ({detalle})", flush=True)
    return resultado


def _noticias_y_archivo(categorias, tema, regiones, prohibidos, ajustes) -> tuple[list, list]:
    """Las noticias de contexto y las del archivo (pipeline de noticias)."""
    noticias = contexto_noticias.seleccionar(_consulta(categorias, tema, regiones),
                                             limite=NOTICIAS_POR_NOTA + (3 if prohibidos else 0))
    if prohibidos:
        sin_prohibidas = [n for n in noticias if not clientes.nombrados(n.titulo, prohibidos)]
        if len(sin_prohibidas) < len(noticias):
            print(f"  Se dejaron afuera {len(noticias) - len(sin_prohibidas)} noticia(s) sobre empresas que no se "
                  "nombran.", flush=True)
        noticias = sin_prohibidas
    noticias = noticias[:NOTICIAS_POR_NOTA]
    print(f"  Noticias de contexto: {len(noticias)}", flush=True)
    reutilizadas = [n for n in noticias if getattr(n, "liberada", False)]
    if reutilizadas:
        print(f"  Reutilizadas de notas rechazadas: {len(reutilizadas)}", flush=True)
    for n in noticias:
        print(f"    - {n.titulo[:80]}", flush=True)
    if not noticias:
        print("  [WARN] No hay noticias scrapeadas: la nota se escribe sin datos concretos.", flush=True)
    # Perspectiva: 1 o 2 noticias de hace más de 3 meses parecidas al tema.
    archivo = contexto_noticias.seleccionar_archivo(_consulta(categorias, tema, regiones),
                                                    limite=1 if ajustes.compacto else ARCHIVO_POR_NOTA,
                                                    excluir=[n.id for n in noticias])
    if prohibidos:
        archivo = [n for n in archivo if not clientes.nombrados(n.titulo, prohibidos)]
    for n in archivo:
        print(f"  Archivo ({contexto_noticias.antiguedad(n.antiguedad_dias)}): {n.titulo[:80]}", flush=True)
    return noticias, archivo


def _orden_juzgada(version: "_Version", juicio: dict) -> tuple:
    """Para quedarse con la mejor versión de una nota de cliente: menos problemas objetivos (datos sin
    respaldo, empresas prohibidas…), después la que el juez aprueba, después mejor nota."""
    return (len(version.codigos), not juicio.get("pasa"), -(juicio.get("calificacion") or 0), *version.orden)


def _generar_nota(categorias, clientes_ids, puntapie_url, persona, tema, regiones, largo, costo,
                  indicaciones=None, cliente_solo=None, entradas=None) -> dict:
    from afterdrive import prompts_ia

    prompts = prompts_ia.instantanea()
    clientes_ids = clientes_ids or []
    regiones = regiones or []
    indicaciones = (indicaciones or "").strip()[:INDICACIONES_MAX] or None
    if indicaciones:
        print(f"  Indicaciones del equipo: {indicaciones[:120]}", flush=True)
    ajustes = llm.ajustes_redaccion()
    # Todas las notas se escriben en el idioma principal (portugués); las
    # regiones eligen el mercado. Las otras versiones se traducen al final.
    idioma = redaccion.idioma_principal()
    voz = redaccion.voz_de_idioma(idioma)

    clientes_docs = []
    for cid in clientes_ids:
        doc = clientes.buscar(col_clientes, cid)
        if doc and clientes.modo(doc) == clientes.MENCIONAR:
            clientes_docs.append(doc)

    # Empresas que ninguna nota puede nombrar: se avisa en el prompt, se dejan afuera las
    # noticias que las tienen en el título y se revisa el texto escrito.
    prohibidos = clientes.no_mencionar(col_clientes)
    if prohibidos:
        print(f"  Empresas que no se pueden nombrar: {len(prohibidos)}", flush=True)

    # Nota de cliente: sin noticias, archivo ni notas del blog; solo su carpeta y su web.
    cliente = None
    if cliente_solo:
        cliente = clientes.buscar(col_clientes, cliente_solo)
        if not cliente:
            return {"success": False, "error": f"No existe el cliente '{cliente_solo}'."}
        prompts["piezas"] = nota_cliente.piezas(persona, categorias, prompts["piezas"])
        tema = tema or f"{cliente['nombre']}: su historia y lo que logró"
        noticias, archivo = nota_cliente.material(cliente, entradas), []
        print(f"  Nota de cliente: {cliente['nombre']} ({len(noticias)} fuente(s) propias)", flush=True)
        for n in noticias:
            print(f"    - {n.titulo[:80]}", flush=True)
        if not noticias:
            return {"success": False, "error": f"No hay información de {cliente['nombre']}: la carpeta no tiene "
                                               "las entradas elegidas y su web no se pudo leer."}
    else:
        noticias, archivo = _noticias_y_archivo(categorias, tema, regiones, prohibidos, ajustes)
    con_archivo = noticias + archivo   # lo que respalda datos y enlaces al revisar
    sin_fijas = nota_cliente.sin_secciones_fijas(cliente, categorias)   # casos de éxito: sin Implicancias ni FAQ

    ejemplos = get_ejemplos_por_tags(categorias, regiones=regiones or None, limit=EJEMPLOS_POR_CATEGORIA)
    ejemplos = ejemplos[: ajustes.max_ejemplos]
    # Notas de AfterDrive by Alephee para citar y enlazar, en el idioma de la nota.
    blog = [] if cliente else notas_blog.relacionadas(_consulta(categorias, tema, regiones), categorias,
                                                      idioma, limite=3 if ajustes.compacto else 4)
    if blog:
        print(f"  Notas del blog para citar si encajan: {len(blog)}", flush=True)
    print(f"  Few-shot: {len(ejemplos)} ejemplo(s) cargado(s) para {categorias}", flush=True)

    cal = _calibracion(persona)
    propios = cal.ejemplos_propios[: max(0, ajustes.max_ejemplos - 1)]
    if cliente:
        # Las correcciones, las notas modelo y la memoria salen de notas de noticias: en un
        # caso de cliente torcían el texto ("qué deja para un distribuidor") y no se usan.
        cal.reglas, cal.aciertos, propios, cal.umbral = [], [], [], None
    if cal.reglas:
        print(f"  Correcciones del equipo: {len(cal.reglas)}", flush=True)
    if propios:
        print(f"  Notas propias bien calificadas como referencia: {len(propios)}", flush=True)
    if cal.umbral is not None:
        print(f"  Umbral del evaluador calibrado con las calificaciones: {cal.umbral}/9", flush=True)

    recientes = [] if cliente else _recientes()
    # Memoria: títulos de las últimas notas, ángulos y palabras clave de las últimas 50,
    # y las aprobadas o publicadas como temas ya tratados.
    mem = memoria(recientes, [] if cliente else _tratadas())
    if mem.angulos or mem.tratados:
        print(f"  Memoria: {len(mem.angulos)} ángulo(s), {len(mem.palabras_clave)} palabra(s) clave y "
              f"{len(mem.tratados)} tema(s) ya tratado(s)", flush=True)
    if not cliente:
        print("  Planificando la nota...", flush=True)
    estructura = redaccion.persona(persona, piezas=prompts["piezas"])["estructura"]
    # El planificador arma notas de noticias (ángulo, implicancias): un caso sigue la persona.
    plan_nota = None if cliente else plan.planificar(
        noticias, _pedido(categorias, tema, indicaciones), estructura,
        publicadas=mem.titulos, angulos=mem.angulos, palabras_clave=mem.palabras_clave, tratados=mem.tratados,
        reglas=cal.reglas,
        contexto=contexto_noticias.formatear(noticias, max_chars=5000, completa=not ajustes.compacto), idioma=voz.idioma,
        notas_blog=[f"{n.titulo}: {n.resumen}" if n.resumen else n.titulo for n in blog],
    )
    if plan_nota:
        print(f"  Plan: {plan_nota['titulo']}", flush=True)

    if cliente:
        puntapie_url = nota_cliente.url_reunion(categorias, idioma) or puntapie_url
    system = _build_system_prompt(categorias, clientes_docs, puntapie_url, persona, regiones, ajustes, largo,
                                  prohibidos, piezas=prompts["piezas"], idioma=idioma, cliente=cliente)
    user_msg = _build_user_prompt(noticias, ejemplos, categorias, tema, ajustes, cal.reglas, plan_nota,
                                  cal.aciertos, propios, blog, indicaciones, archivo)

    # Lo que dicen los resúmenes de las notas del blog también respalda datos (al citarlas).
    extra = " ".join([_formatear_clientes(clientes_docs + ([cliente] if cliente else [])), tema or "",
                      *(n.resumen for n in blog)])
    permitidas = tuple(x for x in [puntapie_url, redaccion.alephee_url(), *(n.url for n in blog),
                                   (cliente or {}).get("url")] if x)
    palabra_clave = (plan_nota or {}).get("palabra_clave", "")

    # Hasta MAX_INTENTOS: si la nota no pasa el saneo o tiene un problema grave
    # (datos sin respaldo, lineamiento crítico, falta una sección fija, repite
    # una nota reciente, no llega al umbral calibrado), se reescribe diciéndole
    # al modelo qué estuvo mal. Queda la mejor.
    mejor: _Version | None = None
    anterior: _Version | None = None
    motivo, pedido, intentos = "", user_msg, 0
    reescrita_por: list[str] = []
    segundo_intento = ""   # "correccion" o "reescritura"
    for intento in range(1, MAX_INTENTOS + 1):
        intentos = intento
        if anterior is not None and not correccion.necesita_reescritura(anterior.codigos):
            # Retocar con el modelo de corrección (barato) en lugar de pagar otra redacción entera.
            segundo_intento = "correccion"
            print("  Corrigiendo la nota...", flush=True)
            articulo = correccion.corregir(anterior.texto, anterior.problemas,
                                          _contexto(noticias, archivo, completa=not ajustes.compacto),
                                           max_tokens=ajustes.max_tokens)
            if articulo is None:
                break
        else:
            if intento > 1:
                segundo_intento = "reescritura"
            print("  Generando nota..." if intento == 1 else f"  Reescribiendo la nota (intento {intento})...",
                  flush=True)
            try:
                articulo, motivo, crudo = _redactar(system, pedido, ajustes)
            except llm.Cancelada:
                raise  # cancelada desde el dashboard: no se guarda ni la mejor versión
            except llm.ErrorLLM as e:
                if mejor:
                    break
                return {"success": False, "error": str(e)}
        if articulo is None:
            print(f"  [WARN] {motivo}. Se descarta esta versión.", flush=True)
            registrar_nota_descartada(
                "fase2", crudo, motivo, tema=tema, persona=persona, categorias=categorias, regiones=regiones,
            )
            continue

        version = _revisar(articulo, con_archivo, extra, voz, ajustes.compacto, palabra_clave, permitidas,
                           recientes, cal.umbral, prohibidos, sin_fijas)
        if mejor is None or version.orden < mejor.orden:
            mejor = version
        anterior = version
        if not version.codigos:
            break
        print(f"  [WARN] La nota tiene problemas: {', '.join(version.codigos)}.", flush=True)
        reescrita_por = version.codigos
        pedido = user_msg + _pedido_de_correccion(version.problemas)

    # La evaluación atrapa sus propios errores: si se canceló mientras
    # evaluaba, el corte llega acá y la nota no se guarda.
    llm.verificar_cancelacion()
    if mejor is None:
        return {"success": False, "error": f"No se obtuvo una nota publicable: {motivo}"}

    # Nota de cliente: el juez (más exigente) corre acá, dentro del bucle. Mientras no pase o
    # tenga un problema objetivo, se corrige con sus motivos, hasta nota_cliente.MAX_RONDAS.
    # Si no llega, queda la mejor versión con su juicio en contra: no se aprueba sola.
    juicio, rondas_juez = None, 0
    if cliente:
        contexto_cli = _contexto(noticias, [], max_chars=juez.NOTICIAS_MAX, completa=not ajustes.compacto)

        def _juzgar(texto):
            print("  Juzgando la nota (editor exigente de notas de cliente)...", flush=True)
            return nota_cliente.juzgar(texto, contexto_cli, cliente, categorias, cal.reglas, prompts["referencia"])

        actual, juicio = mejor, _juzgar(mejor.texto)
        mejor_juicio = juicio
        while (not juicio.get("pasa") or actual.codigos) and not juicio.get("error") \
                and rondas_juez < nota_cliente.MAX_RONDAS:
            rondas_juez += 1
            pedidos = (nota_cliente.problemas_del_juicio(juicio) if not juicio.get("pasa") else []) + actual.problemas
            print(f"  [WARN] El editor no la aprueba: {'; '.join(pedidos)[:200]}", flush=True)
            print(f"  Corrigiendo la nota (ronda {rondas_juez}/{nota_cliente.MAX_RONDAS})...", flush=True)
            texto = correccion.corregir(actual.texto, pedidos, contexto_cli, max_tokens=ajustes.max_tokens,
                                        reglas=nota_cliente.reglas(cliente, categorias))
            if texto is None:
                break
            actual = _revisar(texto, con_archivo, extra, voz, ajustes.compacto, palabra_clave, permitidas,
                              recientes, cal.umbral, prohibidos, sin_fijas)
            juicio = _juzgar(actual.texto)
            if juicio.get("error"):
                break
            if _orden_juzgada(actual, juicio) < _orden_juzgada(mejor, mejor_juicio):
                mejor, mejor_juicio = actual, juicio
        juicio = mejor_juicio
        if juicio.get("error"):
            print(f"  [AVISO] {juicio['error']}", flush=True)
        else:
            print(f"  Juicio final: {'pasa' if juicio['pasa'] else 'NO pasa: queda para revisión manual'} "
                  f"(sugiere {juicio['calificacion']}/5, {rondas_juez} ronda(s) de corrección)", flush=True)

    # Fuentes: las noticias citadas en el texto, las que respaldaron algún dato
    # y las que el plan asignó a una sección. Sin ninguna señal, todas.
    citadas = verificacion.urls_citadas(mejor.texto)
    del_plan = {id(n) for n in plan.noticias_del_plan(plan_nota, noticias)}
    # Los índices de la verificación son de con_archivo (noticias + archivo).
    usadas_todas = [n for i, n in enumerate(con_archivo)
                    if (n.url and n.url.strip().rstrip("/").lower() in citadas) or i in mejor.verificacion.noticias_citadas
                    or id(n) in del_plan]
    ids_archivo = {id(n) for n in archivo}
    usadas = [n for n in usadas_todas if id(n) not in ids_archivo]   # la foto sale de las noticias frescas
    del_archivo = [n for n in usadas_todas if id(n) in ids_archivo]
    # En una nota de cliente, Fuentes es solo su web (los datos de la carpeta no tienen enlace).
    fuentes_nota = nota_cliente.web_de(noticias) if cliente else (usadas or noticias) + del_archivo
    articulo = verificacion.agregar_fuentes(mejor.texto, fuentes_nota, voz.titulo_fuentes)
    evaluacion = mejor.evaluacion

    doc = {
        "contenido": articulo,
        "categorias": categorias,
        "regiones": regiones,
        "idioma": idioma,
        "clientes_mencionados": [c.get("nombre") for c in clientes_docs],
        "puntapie_url": puntapie_url,
        "persona": persona,
        "tema": tema,
        "indicaciones": indicaciones,
        # Lo que encontró cada filtro en el cuerpo (sin la sección de fuentes): empresas_prohibidas, datos_sensibles…
        # Los que frenan quedan vacíos salvo que la corrección no alcanzara.
        **filtros.revisar(mejor.texto, filtros.Contexto(prohibidos)),
        "fuentes": [{"titulo": n.titulo, "url": n.url} for n in noticias],   # la imagen se suma abajo
        "ejemplos_usados": [e.get("url") for e in ejemplos],
        "notas_blog_sugeridas": [n.como_dict() for n in blog],
        "notas_blog_citadas": [n.como_dict() for n in notas_blog.citadas(articulo, blog)],
        "evaluacion": evaluacion,
        "calidad": {
            "puntaje": puntaje(evaluacion) if evaluacion else None,
            "fallas_criticas": fallas_criticas(evaluacion),
            "intentos": intentos,
            "reescrita_por": reescrita_por if intentos > 1 else [],
            "problemas": mejor.codigos,
            "segundo_intento": segundo_intento or None,
            **({"rondas_juez": rondas_juez} if cliente else {}),
        },
        # "cliente": salió solo de la carpeta y la web del cliente (nota_cliente.py); "noticias": el de siempre.
        "pipeline": "cliente" if cliente else "noticias",
        **({"nota_cliente": {"slug": cliente.get("slug"), "nombre": cliente.get("nombre"),
                             "web": cliente.get("url") or None, "entradas": entradas or "todas"}}
           if cliente else {}),
        "verificacion": mejor.verificacion.como_dict(),
        "estilo": mejor.revision.como_dict()["hallazgos"],
        "seo": mejor.revision.seo,
        "plan": plan_nota,
        # Perspectiva histórica: las noticias del archivo que se ofrecieron, cuáles se usaron y su antigüedad.
        "historia": _historia(archivo, {id(n) for n in del_archivo}),
        "parecida_a": mejor.parecida,
        "enlaces_quitados": mejor.enlaces_quitados,
        "calibracion_usada": cal.como_dict(),
        # Con qué prompts se escribió: los actuales o la copia de la IA (Prompts con IA compara los dos).
        "prompts_juego": prompts["juego"],
        "prompts_huella": prompts["huella"],
        "prompts_prueba": {
            "user": user_msg, "contexto": _contexto(noticias, archivo, max_chars=juez.NOTICIAS_MAX),
            "reglas": cal.reglas,
            "opciones": {"categorias": categorias,
                         "clientes": [{k: c[k] for k in ("nombre", "descripcion", "productos") if k in c}
                                      for c in clientes_docs], "puntapie_url": puntapie_url,
                         "persona": persona, "regiones": regiones, "largo": largo,
                         "prohibidos": [{"nombre": c.get("nombre", "")} for c in prohibidos], "idioma": idioma},
        },
        "largo": largo,
        "proveedor": llm.proveedor_activo(),
        "correcciones_usadas": cal.reglas,
        "estado": ESTADO_BORRADOR,
        "generado_en": datetime.datetime.now(datetime.UTC).isoformat(),
    }

    if mejor.embedding:
        doc["embedding"] = mejor.embedding
        doc["embedding_modelo"] = llm.modelo_embeddings()

    # Imagen destacada: una foto de las noticias (primero las que respaldan la
    # nota), elegida con IA si la API paga está en uso. Las fotos de todas
    # quedan en `fuentes` (con lo que opinó la IA) para elegir otra al revisarla.
    usadas_ids = {id(n) for n in usadas}
    titulo = calidad.partes(articulo).titulo
    if cliente:
        # Una nota de cliente lleva solo fotos del cliente (las que mandó y las de su web): sin noticias
        # ajenas, sin bancos de imágenes y sin una descartada de último recurso. Sin foto apta, sale sin foto.
        # Repetir una foto suya en otra nota del mismo cliente es mejor que no tener ninguna.
        eleccion = imagen_destacada.elegir(nota_cliente.para_fotos(noticias), titulo,
                                           criterios_extra=nota_cliente.CRITERIOS_FOTOS, ultimo_recurso=False)
    else:
        eleccion = imagen_destacada.elegir(
            usadas + [n for n in noticias if id(n) not in usadas_ids], titulo, (plan_nota or {}).get("angulo", ""),
            # Si las fotos de estas noticias no alcanzan, más noticias del mismo tema.
            extra=lambda: contexto_noticias.seleccionar(_consulta(categorias, tema, regiones), limite=15),
            excluir=_fotos_de_otras_notas(),
            # Y si tampoco, bancos de imágenes: la nota no sale con menos fotos mientras haya de dónde sacar.
            respaldo=imagenes_respaldo.buscador(titulo, (plan_nota or {}).get("angulo", "")))
    if eleccion.imagen:
        doc["imagen"] = {**eleccion.imagen, "alt": titulo or eleccion.imagen["alt"]}
        print(f"  Imagen destacada: la de '{eleccion.imagen['origen']['titulo'][:60]}'", flush=True)
    else:
        print(f"  [AVISO] La nota se guarda sin imagen destacada: {eleccion.motivo}", flush=True)
    # Las otras van dentro del texto (hubspot.py las reparte entre las secciones).
    doc["imagenes_cuerpo"] = [{**im, "alt": im.get("alt") or im["origen"]["titulo"]} for im in eleccion.cuerpo]
    if doc["imagenes_cuerpo"]:
        print(f"  Imágenes en el cuerpo: {len(doc['imagenes_cuerpo'])}", flush=True)
    # Las de Pixabay no se pueden enlazar para siempre: se guardan en la base ahora, mientras el link vale.
    imagenes_respaldo.guardar_las_que_caducan([doc.get("imagen"), *doc["imagenes_cuerpo"]])
    doc["imagen_eleccion"] = eleccion.como_dict()

    def _fuente(n) -> dict:
        f = {"titulo": n.titulo, "url": n.url}
        if getattr(n, "liberada", False):
            f["reutilizada"] = True   # venía de una nota rechazada
        if n.imagen:
            f["imagen"] = n.imagen["url"]
            veredicto = eleccion.veredictos.get(n.imagen["url"])
            if veredicto:
                f["imagen_apta"], f["imagen_motivo"] = veredicto["apta"], veredicto["motivo"]
                f["imagen_personas"] = veredicto.get("personas", False)
                if "portada" in veredicto:
                    f["imagen_portada"] = veredicto["portada"]
        return f
    doc["fuentes"] = [_fuente(n) for n in (nota_cliente.web_de(noticias) if cliente else noticias)]
    # La bajada de cada foto del texto, en los tres idiomas (hubspot.py la pone debajo de la foto).
    if doc["imagenes_cuerpo"] and epigrafes.completar(doc, eleccion.veredictos):
        print(f"  Epígrafes de las fotos: {sum(1 for im in doc['imagenes_cuerpo'] if im.get('epigrafe'))}", flush=True)
    # Editor crítico (modelo de evaluación): calificación sugerida y si podría aprobarse sola.
    if cliente:
        doc["juicio"] = juicio   # ya se juzgó en el bucle de arriba
    else:
        print("  Juzgando la nota (editor crítico)...", flush=True)
        doc["juicio"] = juez.juzgar(articulo, _contexto(noticias, archivo, max_chars=juez.NOTICIAS_MAX),
                                    cal.reglas, piezas=prompts["referencia"])
    if doc["juicio"].get("error"):
        print(f"  [AVISO] {doc['juicio']['error']}", flush=True)
    else:
        print(f"  Juicio: {'pasa' if doc['juicio']['pasa'] else 'no pasa'} "
              f"(confianza {doc['juicio']['confianza']:.2f}, sugiere {doc['juicio']['calificacion']}/5)", flush=True)
    # Corrector de estilo: lo que la IA hizo mal al redactar, para mostrar al calificarla.
    print("  Revisando la redacción (gramática, tono y estructura)...", flush=True)
    doc["critica"] = critica.criticar(articulo, persona, regiones, idioma, piezas=prompts["referencia"])
    if doc["critica"].get("error"):
        print(f"  [AVISO] {doc['critica']['error']}", flush=True)
    else:
        print(f"  Redacción: {doc['critica']['puntaje']}/10, {len(doc['critica']['errores'])} errores marcados",
              flush=True)
    # Las otras versiones (español e inglés) se traducen ya: se ven y editan en el historial.
    from afterdrive import traducciones
    if traducciones.activas():
        doc["traducciones"] = traducciones.traducir_nota(doc)
    # Un paso de arriba (juez, crítica, imagen, traducciones) pudo tragarse la cancelación: no se guarda igual.
    llm.verificar_cancelacion()
    doc["costo"] = costo.como_dict()   # lo gastado hasta acá: todas las llamadas de esta nota
    guardada = col_notas_fase2.insert_one(dict(doc))  # copia: insert_one agrega un _id no serializable
    nota_id = getattr(guardada, "inserted_id", None)
    if not cliente:
        contexto_noticias.marcar_usadas(noticias)
    print("[OK] Nota guardada en 'notas_fase2'.", flush=True)

    meta = {k: v for k, v in doc.items() if k not in ("embedding", "embedding_modelo", "prompts_prueba")}
    return {"success": True, "contenido": articulo, "meta": meta, "id": str(nota_id) if nota_id else None}


def get_ultima_nota() -> dict | None:
    return col_notas_fase2.find_one({}, sort=[("generado_en", -1)])


def _validar_entorno() -> None:
    """Falla temprano y con mensaje claro si falta configuración crítica."""
    provider = llm.proveedor_activo()
    if provider == "openrouter" and not os.getenv("OPENROUTER_API_KEY"):
        sys.exit("[ERROR] AI_PROVIDER=openrouter pero OPENROUTER_API_KEY no está configurado.")
    if provider == "nvidia" and not os.getenv("NVIDIA_API_KEY"):
        sys.exit("[ERROR] AI_PROVIDER=nvidia pero NVIDIA_API_KEY no está configurado.")
    if provider == "paga" and not llm.paga_configurada("PAGA_MODEL"):
        sys.exit("[ERROR] AI_PROVIDER=paga pero falta PAGA_API_KEY, PAGA_BASE_URL o PAGA_MODEL.")
    if not os.getenv("MONGO_URI"):
        sys.exit("[ERROR] MONGO_URI no está configurado.")


def main(argv: list[str] | None = None) -> int:
    """Línea de comandos (la usa la Cola desde el dashboard). Devuelve el código de salida.

    Sale con 1 si la nota no se generó: si no, la Corrida queda como
    "Terminó bien" aunque no se haya guardado nada.
    """
    parser = argparse.ArgumentParser(description="Generador de notas Fase 2 — AfterDrive")
    parser.add_argument("--categorias", nargs="+", choices=list(CATEGORIAS.keys()), default=["autopartes"])
    parser.add_argument("--clientes", nargs="+", default=[])
    parser.add_argument("--puntapie", type=str, default=None)
    parser.add_argument("--persona", default="comercial",
                        choices=["analitico", "periodistico", "comercial", "divulgativo", "ejecutivo"])
    parser.add_argument("--tema", type=str, default=None)
    parser.add_argument("--indicaciones", type=str, default=None,
                        help="Indicaciones libres para la IA (la caja de Crear nota)")
    parser.add_argument("--largo", choices=list(redaccion.LARGOS), default=redaccion.LARGO_DEFAULT)
    parser.add_argument("--cliente-solo", default=None,
                        help="Nota de cliente: sale solo de la carpeta y la web de este cliente (slug), sin noticias")
    parser.add_argument("--entradas", nargs="+", default=[],
                        help="Con --cliente-solo: ids de las entradas de la carpeta (sin esto, todas)")
    parser.add_argument("--rotar", action="store_true",
                        help="Rotación de categorías: usa 1 o 2 de las pedidas, las menos usadas últimamente")
    parser.add_argument("--regiones", nargs="+", choices=REGION_SLUGS, default=[],
                        help="Regiones objetivo (argentina, brasil, mexico, latinoamerica, europa, china, asia)")
    args = parser.parse_args(argv)
    _validar_entorno()
    categorias = args.categorias
    if args.rotar:
        from afterdrive.generacion import rotacion
        categorias = rotacion.rotar(categorias)

    resultado = generar_nota(
        categorias=categorias,
        clientes_ids=args.clientes,
        puntapie_url=args.puntapie,
        persona=args.persona,
        tema=args.tema,
        indicaciones=args.indicaciones,
        regiones=args.regiones,
        largo=args.largo,
        cliente_solo=args.cliente_solo,
        entradas=args.entradas,
    )

    if not resultado.get("success"):
        print(f"[ERROR] {resultado.get('error')}", flush=True)
        return 1
    print("\n" + "=" * 60)
    print(resultado["contenido"][:1500])
    print("=" * 60, flush=True)
    return 0


if __name__ == "__main__":
    import io
    if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    sys.exit(main())
