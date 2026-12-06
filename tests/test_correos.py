"""Bandeja de correos con Zoho y la IA simulados (no envía nada real ni gasta dinero)."""
import json
from datetime import date
from types import SimpleNamespace

from app import config, correos, db, zoho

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
    assert r == {"correos": [], "zoho": False, "ia": False}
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
