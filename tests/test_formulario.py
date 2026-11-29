"""Respuestas del Google Forms de clientes hacia su carpeta (formulario.py y su API)."""

import mongomock
import pytest

from afterdrive import db as db_module
from afterdrive import formulario
from afterdrive.generacion import nota_cliente

AUTH = {"Authorization": "Bearer clave-form"}


@pytest.fixture
def form_api(api, monkeypatch):
    flask_api, _ = api
    base = mongomock.MongoClient().db
    monkeypatch.setattr(db_module, "col_clientes", base.clientes)
    monkeypatch.setattr(db_module, "col_carpetas", base.carpetas_clientes)
    monkeypatch.setenv("FORM_TOKEN", "clave-form")
    monkeypatch.setenv("FORM_LINK", "https://docs.google.com/forms/d/e/x/viewform?entry.1=CODIGO")
    base.clientes.insert_many([{"slug": "acme", "nombre": "ACME"}, {"slug": "otra", "nombre": "Otra"}])
    return flask_api.app.test_client(), base


def _cuerpo(slug="acme", contenido="20 años", rid="r1", autorizado=True):
    return {"codigo": formulario.link(slug).split("entry.1=")[1], "respuesta_id": rid,
            "autorizado": autorizado,
            "respuestas": [{"titulo": "Formulario: Trayectoria", "contenido": contenido}]}


def test_la_respuesta_cae_en_la_carpeta_de_su_codigo_sin_duplicar(form_api):
    c, base = form_api
    assert c.post("/api/formulario", json=_cuerpo(), headers=AUTH).json["guardadas"] == 1
    assert c.post("/api/formulario", json=_cuerpo(contenido="21 años"), headers=AUTH).status_code == 200
    docs = list(base.carpetas_clientes.find())
    assert [(d["cliente_slug"], d["tipo"], d["contenido"]) for d in docs] == [("acme", "dato", "21 años")]


def test_sin_token_no_entra_y_el_token_no_abre_otra_ruta(form_api):
    c, base = form_api
    assert c.post("/api/formulario", json=_cuerpo()).status_code == 401
    assert c.post("/api/formulario", json=_cuerpo(), headers={"Authorization": "Bearer otro"}).status_code == 401
    assert c.get("/api/carpetas/acme", headers=AUTH).status_code == 401
    assert c.post("/api/run-generacion", headers=AUTH).status_code == 401
    assert base.carpetas_clientes.count_documents({}) == 0


def test_codigo_alterado_o_cliente_borrado_no_guarda(form_api):
    c, base = form_api
    cuerpo = _cuerpo()
    cuerpo["codigo"] = cuerpo["codigo"].replace("acme", "otra")
    assert c.post("/api/formulario", json=cuerpo, headers=AUTH).status_code == 400
    borrado = _cuerpo()
    base.clientes.delete_one({"slug": "acme"})
    assert c.post("/api/formulario", json=borrado, headers=AUTH).status_code == 400
    assert base.carpetas_clientes.count_documents({}) == 0


def test_respuesta_larga_va_en_partes_y_cuerpo_incompleto_se_rechaza(form_api):
    c, base = form_api
    assert c.post("/api/formulario", json=_cuerpo(contenido="x" * 9000), headers=AUTH).json["guardadas"] == 2
    docs = sorted(base.carpetas_clientes.find(), key=lambda d: d["titulo"])
    assert [len(d["contenido"]) for d in docs] == [5000, 4000]
    for roto in ({"respuesta_id": ""}, {"respuestas": []}, {"respuestas": ["texto"]}):
        assert c.post("/api/formulario", json={**_cuerpo(), **roto}, headers=AUTH).status_code == 400


def test_sin_autorizacion_se_guarda_marcado_y_no_llega_a_la_nota(form_api):
    c, base = form_api
    c.post("/api/formulario", json=_cuerpo(autorizado="si"), headers=AUTH)
    assert base.carpetas_clientes.find_one()["titulo"].endswith("(sin autorización)")
    acme = {"slug": "acme", "nombre": "ACME"}
    assert nota_cliente.material(acme, col=base.carpetas_clientes) == []
    c.post("/api/formulario", json=_cuerpo(rid="r2"), headers=AUTH)
    assert len(nota_cliente.material(acme, col=base.carpetas_clientes)) == 1
    with c.session_transaction() as s:
        s["usuario"] = "admin"
    primero = c.get("/api/carpetas/acme").json["datos"][0]["id"]
    assert c.delete(f"/api/carpetas/acme/{primero}").status_code == 200


def test_link_del_cliente_pide_sesion_y_configuracion(form_api, monkeypatch):
    c, _ = form_api
    assert c.get("/api/carpetas/acme/formulario").status_code == 401
    with c.session_transaction() as s:
        s["usuario"] = "admin"
    assert "entry.1=acme." in c.get("/api/carpetas/acme/formulario").json["link"]
    assert c.get("/api/carpetas/nadie/formulario").status_code == 404
    monkeypatch.delenv("FORM_TOKEN")
    assert c.get("/api/carpetas/acme/formulario").status_code == 503
    assert formulario.slug_de("acme.abc") is None
