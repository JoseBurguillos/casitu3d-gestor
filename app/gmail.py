"""Gmail por su API oficial (gratis): leer la bandeja, descargar adjuntos y responder en el mismo hilo.

Conexión (una vez):  python -m app.gmail conectar
  Abre el navegador para que deis permiso con la cuenta de Gmail y guarda el permiso
  permanente (refresh token) en el .env.
Prueba:              python -m app.gmail probar
"""
import base64
import email.utils
import http.server
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser
from email.message import EmailMessage

import httpx

from . import config

TOKEN = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
PERMISOS = "https://www.googleapis.com/auth/gmail.readonly https://www.googleapis.com/auth/gmail.send"
_token = {"valor": "", "caduca": 0.0}
_perfil: dict = {}


def configurado() -> bool:
    return bool(config.GMAIL_CLIENT_ID and config.GMAIL_CLIENT_SECRET and config.GMAIL_REFRESH_TOKEN)


def _acceso() -> str:
    if _token["valor"] and _token["caduca"] > time.time() + 60:
        return _token["valor"]
    d = httpx.post(TOKEN, timeout=20, data={
        "client_id": config.GMAIL_CLIENT_ID, "client_secret": config.GMAIL_CLIENT_SECRET,
        "refresh_token": config.GMAIL_REFRESH_TOKEN, "grant_type": "refresh_token"}).json()
    if "access_token" not in d:
        raise RuntimeError(f"Google no dio acceso: {d.get('error_description') or d.get('error', d)}")
    _token.update(valor=d["access_token"], caduca=time.time() + int(d.get("expires_in", 3600)))
    return _token["valor"]


def _api(metodo: str, ruta: str, **kw) -> dict:
    r = httpx.request(metodo, f"{API}{ruta}", headers={"Authorization": f"Bearer {_acceso()}"}, timeout=30, **kw)
    d = r.json() if r.content else {}
    if r.status_code >= 400:
        raise RuntimeError(f"Gmail respondió {r.status_code}: {(d.get('error') or {}).get('message', d)}")
    return d


def direccion() -> str:
    if not _perfil:
        _perfil.update(_api("GET", "/profile"))
    return _perfil["emailAddress"]


# --- Leer ---------------------------------------------------------------------------
def _b64(dato: str) -> bytes:
    return base64.urlsafe_b64decode(dato + "=" * (-len(dato) % 4))


def _partes(parte: dict):
    yield parte
    for p in parte.get("parts", []) or []:
        yield from _partes(p)


def ids(limite: int = 100) -> list[dict]:
    """Últimos mensajes de la bandeja de entrada y de enviados (los nuestros, también desde gmail.com), solo ids."""
    return _api("GET", "/messages", params={"q": "{in:inbox in:sent} newer_than:60d", "maxResults": limite}).get("messages", [])


def listar(limite: int = 30) -> list[dict]:
    """Últimos correos de la bandeja de entrada que no enviamos nosotros, ya desglosados."""
    lista = _api("GET", "/messages", params={"q": "in:inbox -from:me newer_than:60d", "maxResults": limite}).get("messages", [])
    return [mensaje(m["id"]) for m in lista]


def mensaje(mid: str) -> dict:
    m = _api("GET", f"/messages/{mid}", params={"format": "full"})
    cab = {h["name"].lower(): h["value"] for h in m["payload"].get("headers", [])}
    texto = html = ""
    adjuntos = []
    for p in _partes(m["payload"]):
        tipo, cuerpo = p.get("mimeType", ""), p.get("body", {}) or {}
        if p.get("filename") and cuerpo.get("attachmentId"):
            adjuntos.append({"id": cuerpo["attachmentId"], "nombre": p["filename"], "tamano": cuerpo.get("size", 0)})
        elif tipo == "text/plain" and cuerpo.get("data") and not texto:
            texto = _b64(cuerpo["data"]).decode("utf-8", "replace")
        elif tipo == "text/html" and cuerpo.get("data") and not html:
            html = _b64(cuerpo["data"]).decode("utf-8", "replace")
    nombre, correo = email.utils.parseaddr(cab.get("from", ""))
    return {"id": m["id"], "hilo": m["threadId"], "de": correo, "de_nombre": nombre, "para": cab.get("to", ""),
            "destinatarios": [(n, d) for n, d in email.utils.getaddresses([cab.get("to", "")]) if "@" in d],
            "enviado": "SENT" in (m.get("labelIds") or []),
            "asunto": cab.get("subject", ""), "message_id": cab.get("message-id", ""),
            "fecha_ms": int(m.get("internalDate", 0)), "texto": texto, "html": html, "adjuntos": adjuntos}


def descargar_adjunto(mid: str, adjunto_id: str) -> bytes:
    return _b64(_api("GET", f"/messages/{mid}/attachments/{adjunto_id}")["data"])


# --- Enviar ---------------------------------------------------------------------------
def enviar(para: str, asunto: str, cuerpo: str, hilo: str = "", responde_a: str = "",
           archivos: list[tuple[str, bytes, str]] | None = None) -> dict:
    """Responde en el mismo hilo de Gmail. archivos: (nombre, datos, tipo MIME)."""
    msg = EmailMessage()
    msg["To"], msg["From"], msg["Subject"] = para, direccion(), asunto
    if responde_a:
        msg["In-Reply-To"] = msg["References"] = responde_a
    msg.set_content(cuerpo)
    for nombre, datos, tipo in archivos or []:
        principal, _, secundario = (tipo or "application/octet-stream").partition("/")
        msg.add_attachment(datos, maintype=principal, subtype=secundario or "octet-stream", filename=nombre)
    cuerpo_api = {"raw": base64.urlsafe_b64encode(msg.as_bytes()).decode()}
    if hilo:
        cuerpo_api["threadId"] = hilo
    return _api("POST", "/messages/send", json=cuerpo_api)


# --- Terminal -------------------------------------------------------------------------
def conectar():
    """Abre el navegador, recibe el permiso en una dirección local y guarda el refresh token en el .env."""
    if not (config.GMAIL_CLIENT_ID and config.GMAIL_CLIENT_SECRET):
        sys.exit("Faltan GMAIL_CLIENT_ID y GMAIL_CLIENT_SECRET en el .env")
    estado, recibido = secrets.token_urlsafe(16), {}

    class Receptor(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == estado:
                recibido.update(code=q.get("code", [""])[0], error=q.get("error", [""])[0])
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write("<h2>Listo. Ya puedes cerrar esta pestaña y volver al gestor.</h2>".encode())

        def log_message(self, *_):
            pass

    servidor = http.server.HTTPServer(("127.0.0.1", 0), Receptor)
    redireccion = f"http://127.0.0.1:{servidor.server_port}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": config.GMAIL_CLIENT_ID, "redirect_uri": redireccion, "response_type": "code",
        "scope": PERMISOS, "access_type": "offline", "prompt": "consent", "state": estado})
    print("Abriendo el navegador para dar permiso con la cuenta de Gmail…\nSi no se abre, copia esta dirección:\n" + url)
    webbrowser.open(url)
    hilo = threading.Thread(target=servidor.handle_request)
    hilo.start()
    hilo.join(timeout=600)
    servidor.server_close()
    if not recibido.get("code"):
        sys.exit(f"No se recibió el permiso ({recibido.get('error') or 'tiempo agotado'}).")
    d = httpx.post(TOKEN, timeout=20, data={
        "code": recibido["code"], "client_id": config.GMAIL_CLIENT_ID, "client_secret": config.GMAIL_CLIENT_SECRET,
        "redirect_uri": redireccion, "grant_type": "authorization_code"}).json()
    if "refresh_token" not in d:
        sys.exit(f"Google no dio el permiso permanente: {d}")
    env = config.RAIZ / ".env"
    lineas = [l for l in env.read_text(encoding="utf-8").splitlines() if not l.startswith("GMAIL_REFRESH_TOKEN=")]
    env.write_text("\n".join(lineas + [f"GMAIL_REFRESH_TOKEN={d['refresh_token']}"]) + "\n", encoding="utf-8")
    print("Conectado. Permiso guardado en el .env (GMAIL_REFRESH_TOKEN). Ahora: python -m app.gmail probar")


def probar():
    print("Cuenta:", direccion())
    for m in listar(5):
        print(" -", m["de"], "|", m["asunto"][:60], "| adjuntos:", len(m["adjuntos"]))


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    {"conectar": conectar, "probar": probar}.get(orden, lambda: print(__doc__))()
