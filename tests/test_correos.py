"""Bandeja de correos con Zoho y la IA simulados (no envía nada real ni gasta dinero)."""
import json
from datetime import date
from types import SimpleNamespace

from app import config, correos, db, gmail, zoho

from .conftest import entrar


class ZohoFalso:
    def __init__(self, monkeypatch, mensajes):
        self.enviados = []
        monkeypatch.setattr(zoho, "configurado", lambda: True)
        monkeypatch.setattr(zoho, "cuenta", lambda: {"id": "1", "principal": "casitu@zohomail.eu",
                                                      "direcciones": ["casitu@zohomail.eu", "ayuda@casitu3d.com"]})
        monkeypatch.setattr(zoho, "listar", lambda limite=30: mensajes)
        monkeypatch.setattr(zoho, "contenido", lambda fid, mid: f"<p>Hola, ¿cuándo llega el pedido #1047?</p><p>Gracias</p>")
        self.archivos = []
        monkeypatch.setattr(zoho, "adjuntos", lambda fid, mid: [
            {"attachmentId": "a1", "attachmentName": "figura.jpg", "attachmentSize": 3},
            {"attachmentId": "a2", "attachmentName": "virus.exe", "attachmentSize": 3}])
        monkeypatch.setattr(zoho, "descargar_adjunto", lambda fid, mid, aid: b"JPG")

        def enviar(desde, para, asunto, cuerpo, archivos=None):
            self.enviados.append((desde, para, asunto, cuerpo))
            self.archivos.append(archivos or [])
        monkeypatch.setattr(zoho, "enviar", enviar)


class IAFalsa:
    def __init__(self, monkeypatch, respuesta):
        self.peticiones = []
        monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "sk-test")
        ia = self

        class Cliente:
            def __init__(self, **_):
                self.messages = SimpleNamespace(create=self.create)

            def create(self, **kw):
                ia.peticiones.append(kw)
                return SimpleNamespace(stop_reason="end_turn",
                                       content=[SimpleNamespace(type="text", text=json.dumps(respuesta))])
        monkeypatch.setattr(correos.anthropic, "Anthropic", Cliente)


MENSAJE = {"messageId": "m1", "folderId": "f1", "fromAddress": "carmen@ejemplo.com", "sender": "Carmen",
           "toAddress": "ayuda@casitu3d.com", "subject": "Mi pedido", "receivedTime": "1796500000000"}


def pedido():
    db.crear_pedido({"id": 1047, "nombre": "Carmen", "apellidos": "V", "email": "carmen@ejemplo.com",
                     "creado": date(2026, 12, 1), "personalizado": 0, "fase": 2,
                     "envio_desde": date(2026, 12, 15), "envio_hasta": date(2026, 12, 22), "total": 30},
                    [{"producto": "Clarent", "variante": "Con caja"}])


def test_sin_conexiones_avisa(cliente):
    entrar(cliente)
    r = cliente.get("/api/correos").json()
    assert r == {"correos": [], "zoho": False, "gmail": False, "ia": False}
    assert cliente.post("/api/correos/sincronizar").status_code == 400


def test_trae_vincula_y_prepara_borrador(cliente, monkeypatch):
    pedido()
    ZohoFalso(monkeypatch, [MENSAJE, {**MENSAJE, "messageId": "m2", "fromAddress": "ayuda@casitu3d.com"}])
    ia = IAFalsa(monkeypatch, {"categoria": "estado_pedido", "urgente": False,
                               "nota_para_el_equipo": "Nada especial", "borrador": "Hola Carmen, tu pedido está imprimiéndose."})
    entrar(cliente)
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 1}        # el nuestro no entra
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 0}        # no se duplica
    c = cliente.get("/api/correos").json()["correos"][0]
    assert c["pedido_id"] == 1047 and c["para"] == "ayuda@casitu3d.com" and c["estado"] == "borrador"
    assert "Gracias" in c["cuerpo"] and "<p>" not in c["cuerpo"]
    # La IA recibe el estado real del pedido y el enlace de seguimiento, con salida estructurada y barata
    pet = ia.peticiones[0]
    assert pet["model"] == "claude-haiku-5-5" and pet["output_config"]["effort"] == "low"
    assert "seguimiento/1047" in pet["messages"][0]["content"] and "Imprimiendo" in pet["messages"][0]["content"]


def test_enviar_solo_cuando_se_aprueba(cliente, monkeypatch):
    pedido()
    z = ZohoFalso(monkeypatch, [MENSAJE])
    IAFalsa(monkeypatch, {"categoria": "cancelacion", "urgente": False, "nota_para_el_equipo": "Pide cancelar",
                          "borrador": "Lo revisamos"})
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    cid = cliente.get("/api/correos").json()["correos"][0]["id"]
    c = cliente.get(f"/api/correos/{cid}").json()
    assert c["urgente"] == 1 and c["pedido"]["fase_nombre"] == "Imprimiendo"   # cancelación = delicado
    assert z.enviados == []                                                    # nada sale solo
    cliente.post(f"/api/correos/{cid}/enviar", json={"texto": "Hola Carmen, lo miramos hoy mismo."})
    assert z.enviados == [("ayuda@casitu3d.com", "carmen@ejemplo.com", "Re: Mi pedido", "Hola Carmen, lo miramos hoy mismo.")]
    assert cliente.post(f"/api/correos/{cid}/enviar", json={"texto": "otra vez"}).status_code == 400
    assert db.obtener_pedido(1047)["actividad"][0]["texto"].startswith("Respondido el correo")


def test_descartar(cliente, monkeypatch):
    ZohoFalso(monkeypatch, [MENSAJE])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    cid = cliente.get("/api/correos").json()["correos"][0]["id"]
    assert cliente.post(f"/api/correos/{cid}/descartar").json()["estado"] == "descartado"


def test_texto_plano():
    assert zoho.texto_plano("<div>Hola&nbsp;<b>Ana</b></div><br><style>x{}</style>Adiós") == "Hola\xa0Ana\n\nAdiós"


def test_formulario_de_la_tienda():
    texto = """Código de país:
        ES
      Name:
        Teresa N
      Correo electrónico:
        teresa@ejemplo.es
      Motivo:
        Quiero hacer un pedido
      Numero De Pedido:

      Mensaje:
        ¿Llegaría antes de Reyes?
Gracias"""
    fs = correos.formulario_shopify(texto)
    assert fs["de"] == "teresa@ejemplo.es" and fs["de_nombre"] == "Teresa N" and fs["pedido"] == ""
    assert fs["cuerpo"] == "Motivo: Quiero hacer un pedido\n\n¿Llegaría antes de Reyes?\nGracias"
    assert correos.formulario_shopify("Hola, sin datos") is None


def test_revision_automatica_cada_150_minutos(monkeypatch):
    import asyncio

    from app import main
    esperas, llamadas = [], []

    async def dormir(seg):
        esperas.append(seg)
        if len(esperas) > 2:
            raise asyncio.CancelledError

    monkeypatch.setattr(main.asyncio, "sleep", dormir)
    monkeypatch.setattr(config, "CORREOS_CADA_MIN", 150)
    monkeypatch.setattr(zoho, "configurado", lambda: True)
    monkeypatch.setattr(correos, "sincronizar", lambda: llamadas.append(1) or 0)
    try:
        asyncio.run(main.revisar_correo_periodicamente())
    except asyncio.CancelledError:
        pass
    assert esperas == [300, 9000, 9000] and len(llamadas) == 2     # 5 min al arrancar, luego cada 2 h 30


def test_separa_mensaje_nuevo_de_la_cita():
    t = """Quiero cancelar el 1100, pagué con Klarna.

El dom, 6 dic 2026, 12:48, Casi Tú 3d · Ayuda <ayuda@casitu3d.com> escribió:

Buenos días, Antonio: hemos revisado los dos pedidos."""
    nuevo, citado = correos.separar_cita(t)
    assert nuevo == "Quiero cancelar el 1100, pagué con Klarna."
    assert citado.startswith("El dom, 6 dic") and "Antonio" in citado
    # Gmail parte la línea en dos
    nuevo, citado = correos.separar_cita("Gracias!\n\nEl sáb, 5 dic 2026 a las 18:34, Casi Tú 3d (<ayuda@casitu3d.com>)\nescribió:\n> hola")
    assert nuevo == "Gracias!" and "escribió" in citado
    # Outlook: De / Para
    assert correos.separar_cita("Vale\n\nDe: Casi Tú <ayuda@casitu3d.com>\nEnviado: lunes\nhola")[0] == "Vale"
    # Sin cita
    assert correos.separar_cita("Hola, ¿cuándo llega?") == ("Hola, ¿cuándo llega?", "")


def test_fotos_recibidas_y_enviadas(cliente, monkeypatch, tmp_path):
    import base64
    monkeypatch.setattr(correos, "CARPETA", tmp_path / "correos")
    z = ZohoFalso(monkeypatch, [MENSAJE])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    cid = cliente.get("/api/correos").json()["correos"][0]["id"]
    c = cliente.get(f"/api/correos/{cid}").json()
    recibidas = [a for a in c["adjuntos"] if a["sentido"] == "recibido"]
    assert [a["nombre"] for a in recibidas] == ["figura.jpg"]                # el .exe no se descarga
    r = cliente.get(f"/api/adjuntos/{recibidas[0]['id']}")
    assert r.content == b"JPG" and r.headers["content-type"] == "image/jpeg"

    foto = "data:image/png;base64," + base64.b64encode(b"PNG").decode()
    assert cliente.post(f"/api/correos/{cid}/adjuntos", json={"nombre": "malo.exe", "datos": foto}).status_code == 400
    c = cliente.post(f"/api/correos/{cid}/adjuntos", json={"nombre": "acabado.png", "datos": foto}).json()
    c = cliente.post(f"/api/correos/{cid}/adjuntos", json={"nombre": "otra.png", "datos": foto}).json()
    pendientes = [a for a in c["adjuntos"] if a["pendiente"]]
    assert len(pendientes) == 2
    cliente.delete(f"/api/correos/{cid}/adjuntos/{pendientes[1]['id']}")
    cliente.post(f"/api/correos/{cid}/enviar", json={"texto": "Te mandamos una foto real."})
    assert z.archivos == [[("acabado.png", b"PNG")]]
    c = cliente.get(f"/api/correos/{cid}").json()
    assert not any(a["pendiente"] for a in c["adjuntos"])
    assert cliente.get(f"/api/adjuntos/{recibidas[0]['id']}", cookies={}).status_code in (200, 401)


def test_adjuntos_piden_sesion(cliente):
    assert cliente.get("/api/adjuntos/1").status_code == 401


class GmailFalso:
    """Imita la API de Gmail: mensajes por id, con la etiqueta SENT en los que enviamos desde gmail.com."""
    def __init__(self, monkeypatch, mensajes):
        self.mensajes, self.enviados = {m["id"]: m for m in mensajes}, []
        monkeypatch.setattr(gmail, "configurado", lambda: True)
        monkeypatch.setattr(gmail, "direccion", lambda: "casitu3d@gmail.com")
        monkeypatch.setattr(gmail, "ids", lambda limite=100: [{"id": i} for i in reversed(self.mensajes)])
        monkeypatch.setattr(gmail, "mensaje", lambda mid: self.mensajes[mid])
        monkeypatch.setattr(gmail, "descargar_adjunto", lambda mid, aid: b"JPG")

        def enviar(*a, **kw):
            self.enviados.append((a, kw))
            return {"id": f"enviado{len(self.enviados)}", "threadId": kw.get("hilo")}
        monkeypatch.setattr(gmail, "enviar", enviar)


def gmail_msg(mid, fecha_ms, texto, enviado=False, **extra):
    de, para = ("casitu3d@gmail.com", "Carmen <carmen@ejemplo.com>") if enviado else ("carmen@ejemplo.com", "casitu3d@gmail.com")
    return {"id": mid, "hilo": "t1", "de": de, "de_nombre": "" if enviado else "Carmen", "para": para,
            "destinatarios": [("Carmen", "carmen@ejemplo.com")] if enviado else [("", "casitu3d@gmail.com")],
            "enviado": enviado, "asunto": "Foto para la figura", "message_id": f"<{mid}@mail.gmail.com>",
            "fecha_ms": fecha_ms, "texto": texto, "html": "", "adjuntos": [], **extra}


RECIBIDO = 1796500000000          # MENSAJE["receivedTime"]
MINUTO = 60 * 1000


def utc(ms):
    return correos.datetime.fromtimestamp(ms / 1000, correos.timezone.utc).replace(tzinfo=None).isoformat()


def test_gmail_lee_adjunta_y_responde_en_el_hilo(cliente, monkeypatch, tmp_path):
    import base64
    monkeypatch.setattr(correos, "CARPETA", tmp_path / "correos")
    pedido()
    g = GmailFalso(monkeypatch, [gmail_msg(
        "g1", RECIBIDO, "Hola, os mando la foto del pedido #1047\n\nEl lun, 1 dic escribió:\n> antiguo",
        adjuntos=[{"id": "a1", "nombre": "perro.jpg", "tamano": 3}, {"id": "a2", "nombre": "x.zip", "tamano": 3}])])
    entrar(cliente)
    assert cliente.get("/api/conversaciones").json()["gmail"] is True
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 1}
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 0}          # no se duplica
    c = cliente.get("/api/correos").json()["correos"][0]
    assert c["origen"] == "gmail" and c["pedido_id"] == 1047
    c = cliente.get(f"/api/correos/{c['id']}").json()
    assert c["cuerpo"].startswith("Hola, os mando") and "antiguo" in c["historial"]
    assert [a["nombre"] for a in c["adjuntos"]] == ["perro.jpg"]
    foto = base64.b64encode(b"PNG").decode()
    cliente.post(f"/api/correos/{c['id']}/adjuntos", json={"nombre": "boceto.png", "datos": foto})
    cliente.post(f"/api/correos/{c['id']}/enviar", json={"texto": "¡Recibida!"})
    (para, asunto, texto), kw = g.enviados[0]
    assert (para, asunto, texto) == ("carmen@ejemplo.com", "Re: Foto para la figura", "¡Recibida!")
    assert kw["hilo"] == "t1" and kw["responde_a"] == "<g1@mail.gmail.com>"
    assert kw["archivos"] == [("boceto.png", b"PNG", "image/png")]
    # La copia que Gmail guarda en Enviados no aparece como otra respuesta
    g.mensajes["enviado1"] = gmail_msg("enviado1", RECIBIDO + MINUTO, "¡Recibida!", enviado=True)
    cliente.post("/api/correos/sincronizar")
    hilo = cliente.get(f"/api/conversaciones/{c['id']}").json()
    assert [m["via"] for m in hilo["mensajes"] if m["equipo"]] == ["gestor"]


# --- Respondidos fuera del gestor -------------------------------------------------------
def por_revisar(cliente):
    return [h for h in cliente.get("/api/conversaciones").json()["conversaciones"] if h["estado"] in ("nuevo", "borrador")]


def test_zoho_respondido_desde_la_web_y_el_cliente_vuelve_a_escribir(cliente, monkeypatch):
    nuestro = {**MENSAJE, "messageId": "r1", "carpeta": "Sent", "fromAddress": "ayuda@casitu3d.com",
               "toAddress": "Carmen &lt;carmen@ejemplo.com&gt;", "subject": "Re: Mi pedido",
               "receivedTime": str(RECIBIDO + 30 * MINUTO)}
    z = ZohoFalso(monkeypatch, [MENSAJE])
    monkeypatch.setattr(zoho, "contenido", lambda fid, mid: {"m1": "¿Cuándo llega?", "r1": "Sale el lunes", "m3": "¿Y la caja?"}[mid])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    assert len(por_revisar(cliente)) == 1 and por_revisar(cliente)[0]["respondido"] is None
    # Contestamos desde la web de Zoho: la conversación pasa a respondida, fuera del gestor
    monkeypatch.setattr(zoho, "listar", lambda limite=200: [MENSAJE, nuestro])
    cliente.post("/api/correos/sincronizar")
    h, = cliente.get("/api/conversaciones").json()["conversaciones"]
    assert por_revisar(cliente) == [] and h["estado"] == "enviado"
    assert h["respondido"] == {"via": "zoho", "fecha": utc(RECIBIDO + 30 * MINUTO), "autor": ""}
    assert z.enviados == []
    # El cliente vuelve a escribir después: otra vez por revisar
    otro = {**MENSAJE, "messageId": "m3", "receivedTime": str(RECIBIDO + 60 * MINUTO)}
    monkeypatch.setattr(zoho, "listar", lambda limite=200: [MENSAJE, nuestro, otro])
    cliente.post("/api/correos/sincronizar")
    h, = por_revisar(cliente)
    assert h["respondido"] is None and h["vista"] == "¿Y la caja?"


def test_respondido_desde_el_gestor_con_autor(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [MENSAJE])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    cid = por_revisar(cliente)[0]["id"]
    cliente.post(f"/api/correos/{cid}/enviar", json={"texto": "Hola Carmen"})
    # Zoho guarda una copia en Enviados: se reconoce y no cuenta como respondido fuera
    copia = {**MENSAJE, "messageId": "copia", "carpeta": "Sent", "fromAddress": "ayuda@casitu3d.com",
             "toAddress": "carmen@ejemplo.com", "subject": "Re: Mi pedido",
             "receivedTime": str(int(correos.datetime.now(correos.timezone.utc).timestamp() * 1000))}
    monkeypatch.setattr(zoho, "listar", lambda limite=200: [MENSAJE, copia])
    monkeypatch.setattr(zoho, "contenido", lambda fid, mid: "Hola Carmen" if mid == "copia" else "¿Cuándo llega?")
    cliente.post("/api/correos/sincronizar")
    h, = cliente.get("/api/conversaciones").json()["conversaciones"]
    assert h["estado"] == "enviado" and h["respondido"]["via"] == "gestor" and h["respondido"]["autor"] == "Socio"
    assert len(z.enviados) == 1


def test_gmail_respondido_desde_gmail(cliente, monkeypatch):
    GmailFalso(monkeypatch, [gmail_msg("g1", RECIBIDO, "¿Cuándo llega?"),
                             gmail_msg("g2", RECIBIDO + 5 * MINUTO, "El lunes", enviado=True)])
    entrar(cliente)
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 1}
    h, = cliente.get("/api/conversaciones").json()["conversaciones"]
    assert h["estado"] == "enviado" and h["respondido"] == {"via": "gmail", "fecha": utc(RECIBIDO + 5 * MINUTO), "autor": ""}
    hilo = cliente.get(f"/api/conversaciones/{h['id']}").json()
    assert [(m["equipo"], m["via"]) for m in hilo["mensajes"]] == [(False, ""), (True, "gmail")]


def test_gmail_no_mezcla_envios_a_varios(cliente, monkeypatch):
    masivo = gmail_msg("g9", RECIBIDO + MINUTO, "Felices fiestas", enviado=True,
                       destinatarios=[("", "carmen@ejemplo.com"), ("", "luis@ejemplo.com")])
    GmailFalso(monkeypatch, [gmail_msg("g1", RECIBIDO, "¿Cuándo llega?"), masivo])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    assert len(por_revisar(cliente)) == 1
