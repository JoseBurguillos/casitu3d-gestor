from app import correos, zoho
from .conftest import entrar
from .test_correos import IAFalsa, MENSAJE, ZohoFalso


def mensaje(numero, salida=False):
    c = dict(MENSAJE, messageId=str(numero), receivedTime=str(1796500000000+numero*60000))
    if salida:
        c.update(carpeta="Sent", fromAddress=MENSAJE["toAddress"], toAddress="Carmen &lt;CARMEN@ejemplo.com&gt;")
    return c


def test_conversacion_completa_y_un_solo_borrador_por_persona(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [mensaje(4), mensaje(3), mensaje(2, True), mensaje(1)])
    textos = {"1": "Una caja", "2": "¿Qué nombre quieres?", "3": "Pon Leo", "4": "¿Cuándo saldrá?"}
    monkeypatch.setattr(zoho, "contenido", lambda folder, mid: textos[mid])
    ia = IAFalsa(monkeypatch, {"categoria": "plazos", "urgente": False, "nota_para_el_equipo": "", "borrador": "Lo miro."})
    assert cliente.get("/api/conversaciones").status_code == 401
    entrar(cliente)
    assert correos.sincronizar() == 3
    assert correos.sincronizar() == 0
    assert len(ia.peticiones) == 1
    prompt = ia.peticiones[0]["messages"][0]["content"]
    assert prompt.index("Una caja") < prompt.index("¿Qué nombre") < prompt.index("Pon Leo") < prompt.index("¿Cuándo")
    resumen, = cliente.get("/api/conversaciones").json()["conversaciones"]
    assert "mensajes" not in resumen
    hilo = cliente.get("/api/conversaciones/1").json()
    assert hilo["id"] == resumen["id"] == 4
    assert [m["equipo"] for m in hilo["mensajes"]] == [False, True, False, False]
    assert [m["texto"] for m in hilo["mensajes"]] == list(textos.values())
    assert hilo["actual"]["borrador"] == "Lo miro."
    assert cliente.post("/api/correos/1/enviar", json={"texto": "obsoleto"}).status_code == 400
    assert not z.enviados
    cliente.post("/api/correos/4/descartar")
    assert cliente.get("/api/conversaciones/4").json()["estado"] == "descartado"
    assert cliente.put("/api/correos/4/borrador", json={"texto":"tardío"}).status_code == 409
    textos["5"] = "Una pregunta más"
    monkeypatch.setattr(zoho, "listar", lambda _: [mensaje(5)])
    correos.sincronizar()
    assert len(ia.peticiones) == 2
    assert "Lo miro." not in ia.peticiones[1]["messages"][0]["content"]
    assert cliente.get("/api/conversaciones/4").json()["estado"] == "borrador"


def test_respuesta_local_no_se_duplica_ni_se_mezcla_con_otro_cliente(cliente, monkeypatch):
    ZohoFalso(monkeypatch, [mensaje(1)])
    entrar(cliente)
    correos.sincronizar()
    monkeypatch.setattr(zoho, "enviar", lambda *_: {"data": {"messageId": "2"}})
    cliente.post("/api/correos/1/enviar", json={"texto": "Ya está lista"})
    otro = dict(mensaje(3), fromAddress="otro@ejemplo.com")
    monkeypatch.setattr(zoho, "listar", lambda _: [mensaje(2, True), otro])
    correos.sincronizar()
    h = cliente.get("/api/conversaciones/1").json()
    assert h["estado"] == "enviado"
    assert len(h["mensajes"]) == 2 and h["mensajes"][1]["texto"] == "Ya está lista"
    assert len(correos.conversaciones()) == 2
    assert cliente.post("/api/correos/1/descartar").status_code == 409


def test_zoho_pagina_entrada_y_salida(monkeypatch):
    monkeypatch.setattr(zoho, "cuenta", lambda: {"id":"x"})

    def api(metodo, ruta, params=None):
        if ruta.endswith("/folders"):
            return {"data": [{"folderId": k, "folderType": k} for k in ["Inbox","Drafts","Sent"]]}
        assert params["folderId"] != "Drafts"
        return {"data": [] if params.get("includearchive") else [mensaje(1), mensaje(2)] if params["start"]==1 else [mensaje(3)]}

    monkeypatch.setattr(zoho, "_api", api)
    assert [m["carpeta"] for m in zoho.listar(2)] == ["Inbox"]*3+["Sent"]*3
