"""
formulario.py — Respuestas del Google Forms de clientes hacia su carpeta.

Interfaz:
    link(slug) -> str | None                      el formulario con el código del cliente ya puesto
    slug_de(codigo) -> str | None                 de quién es una respuesta (None si el código no es válido)
    entradas(slug, body) -> ([doc], None) | (None, error)
    guardar(col, docs)                            sin duplicar al reenviar

Un solo formulario para todos (scripts/formulario_clientes.gs). Cada cliente
recibe el link con su código firmado, así nadie escribe en la carpeta de otro
cambiando el nombre. Entorno: FORM_TOKEN (firma los códigos y autoriza el
envío) y FORM_LINK (el link prellenado con la palabra CODIGO).
"""

from __future__ import annotations

import hashlib
import hmac
import os

from bson import ObjectId

from afterdrive import carpetas

MARCA = "CODIGO"
MAX_RESPUESTAS = 40


def _firma(slug: str) -> str:
    return hmac.new(os.getenv("FORM_TOKEN", "").encode(), slug.encode(), hashlib.sha256).hexdigest()[:20]


def link(slug: str) -> str | None:
    plantilla = os.getenv("FORM_LINK", "")
    if not os.getenv("FORM_TOKEN") or MARCA not in plantilla:
        return None
    # El slug y la firma son [a-z0-9-.]: no hace falta escaparlos.
    return plantilla.replace(MARCA, f"{slug}.{_firma(slug)}")


def slug_de(codigo) -> str | None:
    if not os.getenv("FORM_TOKEN") or not isinstance(codigo, str):
        return None
    slug, _, firma = codigo.strip().rpartition(".")
    return slug if slug and hmac.compare_digest(firma.encode(), _firma(slug).encode()) else None


def entradas(slug: str, body: dict) -> tuple[list[dict] | None, str | None]:
    """Una entrada `dato` de la carpeta por cada respuesta; las muy largas, en partes (no se recorta).

    Sin `autorizado` las entradas se guardan igual, marcadas, y no llegan a ninguna nota.
    """
    respuesta_id, respuestas = body.get("respuesta_id"), body.get("respuestas")
    if not isinstance(respuesta_id, str) or not 0 < len(respuesta_id) <= 200:
        return None, "Falta 'respuesta_id'."
    if not isinstance(respuestas, list) or not 0 < len(respuestas) <= MAX_RESPUESTAS:
        return None, "Faltan las respuestas."
    autorizado = body.get("autorizado") is True
    marca = "" if autorizado else " (sin autorización)"
    tope = carpetas.CAMPOS[carpetas.DATO]["contenido"][0]
    docs = []
    for r in respuestas:
        r = r if isinstance(r, dict) else {}
        titulo, contenido = r.get("titulo"), r.get("contenido")
        if not isinstance(titulo, str) or not isinstance(contenido, str):
            return None, "Cada respuesta lleva 'titulo' y 'contenido' de texto."
        contenido = contenido.strip()
        partes = [contenido[i:i + tope] for i in range(0, len(contenido), tope)] or [""]
        for n, parte in enumerate(partes, 1):
            sufijo = (f" ({n}/{len(partes)})" if len(partes) > 1 else "") + marca
            doc, error = carpetas.nueva_entrada(carpetas.DATO, {"titulo": titulo + sufijo, "contenido": parte})
            if error:
                return None, error
            docs.append({**doc, "cliente_slug": slug, "respuesta_id": respuesta_id, "autorizado": autorizado})
    return docs, None


def guardar(col, docs: list[dict]) -> None:
    """El _id sale del cliente, la respuesta y el título: reenviar pisa lo mismo, aun en paralelo."""
    for d in docs:
        clave = "\n".join((d["cliente_slug"], d["respuesta_id"], d["titulo"]))
        _id = ObjectId(hashlib.sha256(clave.encode()).digest()[:12])
        col.replace_one({"_id": _id}, {**d, "_id": _id}, upsert=True)
