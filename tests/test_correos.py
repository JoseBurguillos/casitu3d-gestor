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
        self.carpeta_enviados, self.hilos = [], {}      # lo que hay en Enviados y en cada conversación de Zoho
        monkeypatch.setattr(zoho, "enviados", lambda limite=200: self.carpeta_enviados)
        monkeypatch.setattr(zoho, "hilo", lambda tid: self.hilos.get(tid, []))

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


def test_gmail_lee_adjunta_y_responde_en_el_hilo(cliente, monkeypatch, tmp_path):
    import base64
    monkeypatch.setattr(correos, "CARPETA", tmp_path / "correos")
    pedido()
    m = {"id": "g1", "hilo": "t1", "de": "carmen@ejemplo.com", "de_nombre": "Carmen", "para": "casitu3d@gmail.com",
         "asunto": "Foto para la figura", "message_id": "<abc@mail.gmail.com>", "fecha_ms": 1796500000000,
         "texto": "Hola, os mando la foto del pedido #1047\n\nEl lun, 1 dic escribió:\n> antiguo", "html": "",
         "adjuntos": [{"id": "a1", "nombre": "perro.jpg", "tamano": 3}, {"id": "a2", "nombre": "x.zip", "tamano": 3}]}
    propio = {**m, "id": "g2", "de": "casitu3d@gmail.com"}
    enviados = []
    monkeypatch.setattr(gmail, "configurado", lambda: True)
    monkeypatch.setattr(gmail, "direccion", lambda: "casitu3d@gmail.com")
    monkeypatch.setattr(gmail, "listar", lambda limite=30: [m, propio])
    monkeypatch.setattr(gmail, "mensaje", lambda mid: m)
    monkeypatch.setattr(gmail, "descargar_adjunto", lambda mid, aid: b"JPG")
    monkeypatch.setattr(gmail, "hilo", lambda tid: [])
    monkeypatch.setattr(gmail, "enviar", lambda *a, **kw: enviados.append((a, kw)))
    entrar(cliente)
    assert cliente.get("/api/correos").json()["gmail"] is True
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 1}          # el nuestro no entra
    c = cliente.get("/api/correos").json()["correos"][0]
    assert c["origen"] == "gmail" and c["pedido_id"] == 1047
    c = cliente.get(f"/api/correos/{c['id']}").json()
    assert c["cuerpo"].startswith("Hola, os mando") and "antiguo" in c["historial"]
    assert [a["nombre"] for a in c["adjuntos"]] == ["perro.jpg"]
    foto = base64.b64encode(b"PNG").decode()
    cliente.post(f"/api/correos/{c['id']}/adjuntos", json={"nombre": "boceto.png", "datos": foto})
    cliente.post(f"/api/correos/{c['id']}/enviar", json={"texto": "¡Recibida!"})
    (para, asunto, texto), kw = enviados[0]
    assert (para, asunto, texto) == ("carmen@ejemplo.com", "Re: Foto para la figura", "¡Recibida!")
    assert kw["hilo"] == "t1" and kw["responde_a"] == "<abc@mail.gmail.com>"
    assert kw["archivos"] == [("boceto.png", b"PNG", "image/png")]


# --- Respondidos fuera del gestor -------------------------------------------------------
RECIBIDO = 1796500000000          # MENSAJE["receivedTime"]
HORA = 3600 * 1000


def por_revisar(cliente):
    return [c for c in cliente.get("/api/correos").json()["correos"]
            if c["estado"] in ("nuevo", "borrador") and not c["respondido_fuera"]]


def test_zoho_respondido_desde_la_web_por_asunto(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [MENSAJE])
    # Una respuesta ANTERIOR al correo (otra conversación) no cuenta; la de después, con "RE: Re:", sí
    z.carpeta_enviados = [
        {"fromAddress": "ayuda@casitu3d.com", "toAddress": "&lt;carmen@ejemplo.com&gt;", "subject": "Re: Mi pedido",
         "receivedTime": str(RECIBIDO - HORA)},
        {"fromAddress": "ayuda@casitu3d.com", "toAddress": "otra@ejemplo.com", "subject": "Re: Mi pedido",
         "receivedTime": str(RECIBIDO + HORA)}]
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    assert len(por_revisar(cliente)) == 1                          # todavía nadie le ha contestado a Carmen
    z.carpeta_enviados.append({"fromAddress": "ayuda@casitu3d.com", "toAddress": "Carmen &lt;Carmen@Ejemplo.com&gt;",
                               "subject": "RE: Re: Mi pedido", "receivedTime": str(RECIBIDO + 2 * HORA)})
    cliente.post("/api/correos/sincronizar")
    c = cliente.get("/api/correos").json()["correos"][0]
    assert por_revisar(cliente) == []
    assert c["estado"] == "nuevo" and c["respondido_fuera"] == correos._cuando(RECIBIDO + 2 * HORA)
    assert c["enviado_el"] is None and z.enviados == []           # no se confunde con lo enviado desde el gestor


def test_zoho_respondido_en_la_conversacion_y_el_cliente_vuelve_a_escribir(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [{**MENSAJE, "threadId": "h1"}])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    # Respondemos desde Zoho cambiando el asunto: se reconoce por la conversación
    z.hilos["h1"] = [{"messageId": "m1", "fromAddress": "carmen@ejemplo.com", "receivedTime": str(RECIBIDO)},
                     {"messageId": "r1", "fromAddress": "ayuda@casitu3d.com", "receivedTime": str(RECIBIDO + HORA)}]
    # El cliente contesta a nuestra respuesta: ese correo nuevo tiene que quedar por revisar
    nuevo = {**MENSAJE, "messageId": "m3", "threadId": "h1", "subject": "Re: Mi pedido", "receivedTime": str(RECIBIDO + 2 * HORA)}
    z.hilos["h1"].append({"messageId": "m3", "fromAddress": "carmen@ejemplo.com", "receivedTime": str(RECIBIDO + 2 * HORA)})
    monkeypatch.setattr(zoho, "listar", lambda limite=30: [nuevo, {**MENSAJE, "threadId": "h1"}])
    cliente.post("/api/correos/sincronizar")
    lista = {c["externo_id"]: c for c in cliente.get("/api/correos").json()["correos"]}
    assert lista["m1"]["respondido_fuera"] == correos._cuando(RECIBIDO + HORA)
    assert lista["m3"]["respondido_fuera"] == "" and [c["externo_id"] for c in por_revisar(cliente)] == ["m3"]


def test_respondido_desde_el_gestor_no_se_toca(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [MENSAJE])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    cid = cliente.get("/api/correos").json()["correos"][0]["id"]
    cliente.post(f"/api/correos/{cid}/enviar", json={"texto": "Hola Carmen"})
    z.carpeta_enviados = [{"fromAddress": "ayuda@casitu3d.com", "toAddress": "carmen@ejemplo.com",
                           "subject": "Re: Mi pedido", "receivedTime": str(RECIBIDO + HORA)}]
    cliente.post("/api/correos/sincronizar")
    c = cliente.get(f"/api/correos/{cid}").json()
    assert c["estado"] == "enviado" and c["respondido_fuera"] == ""


def test_si_falla_la_comprobacion_los_correos_entran_igual(cliente, monkeypatch):
    z = ZohoFalso(monkeypatch, [MENSAJE])
    monkeypatch.setattr(zoho, "enviados", lambda limite=200: (_ for _ in ()).throw(RuntimeError("Zoho caído")))
    entrar(cliente)
    assert cliente.post("/api/correos/sincronizar").json() == {"nuevos": 1}


def test_gmail_respondido_desde_gmail(cliente, monkeypatch):
    m = {"id": "g1", "hilo": "t1", "de": "carmen@ejemplo.com", "de_nombre": "Carmen", "para": "casitu3d@gmail.com",
         "asunto": "Hola", "message_id": "<abc@mail.gmail.com>", "fecha_ms": RECIBIDO, "texto": "¿Cuándo llega?",
         "html": "", "adjuntos": []}
    otro = {**m, "id": "g3", "hilo": "t2", "fecha_ms": RECIBIDO + 3 * HORA}
    hilos = {"t1": [{"id": "g1", "fecha_ms": RECIBIDO, "enviado": False},
                    {"id": "g2", "fecha_ms": RECIBIDO + HORA, "enviado": True},          # respuesta desde gmail.com
                    {"id": "g4", "fecha_ms": RECIBIDO + 2 * HORA, "enviado": False}],    # el cliente vuelve a escribir
             "t2": [{"id": "g0", "fecha_ms": RECIBIDO - HORA, "enviado": True},          # respuesta antigua
                    {"id": "g3", "fecha_ms": RECIBIDO + 3 * HORA, "enviado": False}]}
    vuelve = {**m, "id": "g4", "fecha_ms": RECIBIDO + 2 * HORA}
    monkeypatch.setattr(gmail, "configurado", lambda: True)
    monkeypatch.setattr(gmail, "direccion", lambda: "casitu3d@gmail.com")
    monkeypatch.setattr(gmail, "listar", lambda limite=30: [m, otro, vuelve])
    monkeypatch.setattr(gmail, "mensaje", lambda mid: m)
    monkeypatch.setattr(gmail, "hilo", lambda tid: hilos[tid])
    entrar(cliente)
    cliente.post("/api/correos/sincronizar")
    lista = {c["externo_id"]: c for c in cliente.get("/api/correos").json()["correos"]}
    assert lista["g1"]["respondido_fuera"] == correos._cuando(RECIBIDO + HORA)
    assert lista["g3"]["respondido_fuera"] == "" and lista["g4"]["respondido_fuera"] == ""
    assert sorted(c["externo_id"] for c in por_revisar(cliente)) == ["g3", "g4"]


def test_asunto_base():
    assert correos._asunto_base("RE: Re:  Mi pedido") == correos._asunto_base("mi pedido") == "mi pedido"
    assert correos._asunto_base("RV: Fwd: Hola &amp; adiós") == "hola & adiós"
