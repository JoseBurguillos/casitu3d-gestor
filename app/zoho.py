"""Zoho Mail por su API (centro de datos de Europa).

Conexión (una vez):  python -m app.zoho conectar
  Pide el código que genera la consola de API de Zoho (Self Client) y guarda el permiso
  permanente (refresh token) en el .env. El código no se muestra ni se guarda en ningún otro sitio.
Prueba:              python -m app.zoho probar
"""
import getpass
import html
import re
import sys
import time

import httpx

from . import config

CUENTAS = "https://accounts.zoho.eu"
API = "https://mail.zoho.eu/api"
_token = {"valor": "", "caduca": 0.0}
_cuenta: dict = {}


def configurado() -> bool:
    return bool(config.ZOHO_CLIENT_ID and config.ZOHO_CLIENT_SECRET and config.ZOHO_REFRESH_TOKEN)


def _acceso() -> str:
    if _token["valor"] and _token["caduca"] > time.time() + 60:
        return _token["valor"]
    r = httpx.post(f"{CUENTAS}/oauth/v2/token", timeout=20, data={
        "refresh_token": config.ZOHO_REFRESH_TOKEN, "client_id": config.ZOHO_CLIENT_ID,
        "client_secret": config.ZOHO_CLIENT_SECRET, "grant_type": "refresh_token"})
    datos = r.json()
    if "access_token" not in datos:
        raise RuntimeError(f"Zoho no dio acceso: {datos.get('error', datos)}")
    _token.update(valor=datos["access_token"], caduca=time.time() + int(datos.get("expires_in", 3600)))
    return _token["valor"]


def _api(metodo: str, ruta: str, **kw) -> dict:
    r = httpx.request(metodo, f"{API}{ruta}", headers={"Authorization": f"Zoho-oauthtoken {_acceso()}"},
                      timeout=30, **kw)
    datos = r.json() if r.content else {}
    if r.status_code >= 400:
        estado = datos.get("status", {}) if isinstance(datos, dict) else {}
        raise RuntimeError(f"Zoho respondió {r.status_code}: {estado.get('description') or str(datos)[:200]}")
    return datos


def cuenta() -> dict:
    """Cuenta principal: id, dirección principal y alias desde los que se puede enviar."""
    if not _cuenta:
        c = _api("GET", "/accounts")["data"][0]
        direcciones = [d["fromAddress"] for d in c.get("sendMailDetails", []) if d.get("fromAddress") and d.get("status")]
        direcciones += [e["mailId"] for e in c.get("emailAddress", []) if e.get("mailId") and e["mailId"] not in direcciones]
        _cuenta.update(id=c["accountId"], principal=c.get("primaryEmailAddress") or c.get("mailboxAddress"),
                       direcciones=direcciones or [c.get("primaryEmailAddress")])
    return _cuenta


def carpeta_entrada() -> str:
    for f in _api("GET", f"/accounts/{cuenta()['id']}/folders")["data"]:
        if f.get("folderType") == "Inbox" or f.get("folderName", "").lower() == "inbox":
            return f["folderId"]
    raise RuntimeError("No encuentro la bandeja de entrada")


def carpeta_enviados() -> str:
    for f in _api("GET", f"/accounts/{cuenta()['id']}/folders")["data"]:
        if f.get("folderType") == "Sent":            # el tipo, no el nombre: una carpeta del usuario puede llamarse igual
            return f["folderId"]
    raise RuntimeError("No encuentro la carpeta de enviados")


def enviados(limite: int = 200) -> list[dict]:
    """Últimos correos que enviamos (desde la web de Zoho, el móvil o el gestor), solo cabeceras."""
    datos = _api("GET", f"/accounts/{cuenta()['id']}/messages/view",
                 params={"folderId": carpeta_enviados(), "limit": limite, "sortorder": "false"})
    return datos.get("data", [])


def hilo(thread_id: str) -> list[dict]:
    """Todos los correos de una conversación, también los que enviamos nosotros."""
    datos = _api("GET", f"/accounts/{cuenta()['id']}/messages/view",
                 params={"threadId": thread_id, "includesent": "true", "limit": 100})
    return datos.get("data", [])


def listar(limite: int = 50) -> list[dict]:
    """Últimos correos de la bandeja de entrada (solo cabeceras)."""
    datos = _api("GET", f"/accounts/{cuenta()['id']}/messages/view",
                 params={"folderId": carpeta_entrada(), "limit": limite, "sortorder": "false"})
    return datos.get("data", [])


def contenido(folder_id: str, message_id: str) -> str:
    datos = _api("GET", f"/accounts/{cuenta()['id']}/folders/{folder_id}/messages/{message_id}/content")
    return datos.get("data", {}).get("content", "")


def texto_plano(contenido_html: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", contenido_html)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", t)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def adjuntos(folder_id: str, message_id: str) -> list[dict]:
    """Adjuntos de un correo recibido (incluidas las fotos pegadas dentro del texto)."""
    d = _api("GET", f"/accounts/{cuenta()['id']}/folders/{folder_id}/messages/{message_id}/attachmentinfo",
             params={"includeInline": "true"}).get("data", {})
    vistos, lista = set(), []
    for a in (d.get("attachments") or []) + (d.get("inline") or []):   # la misma foto puede venir en las dos listas
        clave = (a.get("attachmentName"), a.get("attachmentSize"))
        if a.get("attachmentId") not in vistos and clave not in vistos:
            vistos.update({a.get("attachmentId"), clave})
            lista.append(a)
    return lista


def descargar_adjunto(folder_id: str, message_id: str, adjunto_id: str) -> bytes:
    r = httpx.get(f"{API}/accounts/{cuenta()['id']}/folders/{folder_id}/messages/{message_id}/attachments/{adjunto_id}",
                  headers={"Authorization": f"Zoho-oauthtoken {_acceso()}", "Accept": "application/octet-stream"},
                  timeout=60)
    r.raise_for_status()
    return r.content


def subir_adjunto(nombre: str, datos: bytes) -> dict:
    """Sube un archivo a Zoho para adjuntarlo después a un envío."""
    r = httpx.post(f"{API}/accounts/{cuenta()['id']}/messages/attachments", params={"fileName": nombre},
                   headers={"Authorization": f"Zoho-oauthtoken {_acceso()}", "Content-Type": "application/octet-stream"},
                   content=datos, timeout=60)
    datos_r = r.json() if r.content else {}
    if r.status_code >= 400:
        raise RuntimeError(f"Zoho no aceptó el adjunto {nombre}: {datos_r}")
    d = datos_r["data"]
    d = d[0] if isinstance(d, list) else d
    return {"storeName": d["storeName"], "attachmentPath": d["attachmentPath"], "attachmentName": d["attachmentName"]}


def enviar(desde: str, para: str, asunto: str, cuerpo: str, archivos: list[tuple[str, bytes]] | None = None) -> dict:
    datos = {"fromAddress": desde, "toAddress": para, "subject": asunto, "content": cuerpo, "mailFormat": "plaintext"}
    if archivos:
        datos["attachments"] = [subir_adjunto(nombre, contenido) for nombre, contenido in archivos]
    return _api("POST", f"/accounts/{cuenta()['id']}/messages", json=datos)


# --- Terminal -------------------------------------------------------------------
def conectar():
    if not (config.ZOHO_CLIENT_ID and config.ZOHO_CLIENT_SECRET):
        sys.exit("Faltan ZOHO_CLIENT_ID y ZOHO_CLIENT_SECRET en el .env")
    codigo = getpass.getpass("Pega el código de la consola de Zoho (no se verá): ").strip()
    r = httpx.post(f"{CUENTAS}/oauth/v2/token", timeout=20, data={
        "code": codigo, "client_id": config.ZOHO_CLIENT_ID, "client_secret": config.ZOHO_CLIENT_SECRET,
        "grant_type": "authorization_code"}).json()
    if "refresh_token" not in r:
        sys.exit(f"Zoho no aceptó el código: {r.get('error', r)}. Genera otro (caduca en pocos minutos).")
    env = config.RAIZ / ".env"
    lineas = [l for l in env.read_text(encoding="utf-8").splitlines() if not l.startswith("ZOHO_REFRESH_TOKEN=")]
    env.write_text("\n".join(lineas + [f"ZOHO_REFRESH_TOKEN={r['refresh_token']}"]) + "\n", encoding="utf-8")
    print("Conectado. Permiso guardado en el .env (ZOHO_REFRESH_TOKEN). Ahora: python -m app.zoho probar")


def probar():
    c = cuenta()
    print("Cuenta:", c["principal"], "| puede enviar desde:", ", ".join(c["direcciones"]))
    correos = listar(5)
    print(f"Últimos {len(correos)} correos de la bandeja:")
    for m in correos:
        print(" -", m.get("fromAddress"), "->", m.get("toAddress"), "|", (m.get("subject") or "")[:60])


if __name__ == "__main__":
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    {"conectar": conectar, "probar": probar}.get(orden, lambda: print(__doc__))()
