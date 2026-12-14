"""Suscripciones Web Push y entregas persistentes del taller."""
import base64
import json
import logging
from datetime import datetime
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

from . import config, db, fases

log = logging.getLogger(__name__)
ESQUEMA = """
CREATE TABLE IF NOT EXISTS avisos_claves (id INTEGER PRIMARY KEY CHECK(id=1), pem TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS avisos_dispositivos (
    endpoint TEXT PRIMARY KEY, usuario TEXT NOT NULL, datos TEXT NOT NULL, correo_desde INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS avisos_entregados (
    endpoint TEXT REFERENCES avisos_dispositivos(endpoint) ON DELETE CASCADE,
    evento TEXT NOT NULL,
    PRIMARY KEY (endpoint, evento)
);
"""
vapid = Vapid()
publica = ""


def iniciar():
    global publica, vapid
    with db.conectar() as con:
        con.executescript(ESQUEMA)
        con.execute("BEGIN IMMEDIATE")
        fila = con.execute("SELECT pem FROM avisos_claves WHERE id=1").fetchone()
        if fila:
            vapid = Vapid.from_pem(fila["pem"].encode("ascii"))
        else:
            vapid.generate_keys()
            con.execute("INSERT INTO avisos_claves VALUES (1, ?)", (vapid.private_pem().decode("ascii"),))
        punto = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        publica = base64.urlsafe_b64encode(punto).decode("ascii").rstrip("=")


def valido(endpoint: str) -> bool:
    url = urlsplit(endpoint)
    host = url.hostname or ""
    return (url.scheme == "https" and url.netloc == host and not url.fragment and len(url.path) > 1
            and (host in {"fcm.googleapis.com", "updates.push.services.mozilla.com",
                         "web.push.apple.com", "push.services.mozilla.com"}
                 or host.endswith((".push.apple.com", ".notify.windows.com"))))


def suscribir(usuario: str, datos: dict):
    with db.conectar() as con:
        con.execute(
            """INSERT INTO avisos_dispositivos (endpoint, usuario, datos, correo_desde)
               VALUES (?, ?, ?, (SELECT COALESCE(MAX(id), 0) FROM correos))
               ON CONFLICT(endpoint) DO UPDATE SET usuario=excluded.usuario, datos=excluded.datos""",
            (datos["endpoint"], usuario, json.dumps(datos)))


def suscrito(endpoint: str, usuario: str) -> bool:
    with db.conectar() as con:
        return con.execute("SELECT 1 FROM avisos_dispositivos WHERE endpoint=? AND usuario=?",
                           (endpoint, usuario)).fetchone() is not None


def borrar(endpoint: str, usuario: str):
    with db.conectar() as con:
        con.execute("DELETE FROM avisos_dispositivos WHERE endpoint=? AND usuario=?", (endpoint, usuario))


def _eventos(con, hoy):
    pedidos = con.execute(
        """SELECT p.id, p.fase, p.envio_hasta, p.creado, p.fase_actualizada
           FROM pedidos p WHERE p.oculto = 0 AND p.fase < ?""", (fases.ENVIADO,))
    for p in pedidos:
        pedido = p["id"]
        destino = f"/panel/tablero.html?pedido={pedido}"
        limite = p["envio_hasta"]
        if limite < hoy.isoformat():
            yield (f"atrasado:{pedido}:{limite}", "Pedido atrasado",
                   f"El pedido #{pedido} ya ha superado su fecha límite.", destino, 0)
        elif limite == hoy.isoformat():
            yield (f"vence:{pedido}:{limite}", "Pedido con envío para hoy",
                   f"Hoy vence el plazo de envío del pedido #{pedido}.", destino, 0)
        else:
            marca = p["fase_actualizada"] or p["creado"]
            if (hoy - datetime.fromisoformat(marca).date()).days >= config.AVISO_SIN_MOVIMIENTO_DIAS:
                yield (f"parado:{pedido}:{p['fase']}:{marca}", "Pedido sin movimiento",
                       f"El pedido #{pedido} lleva varios días en la misma fase.", destino, 0)
    for c in con.execute("""SELECT id FROM (
        SELECT id, estado, row_number() OVER (PARTITION BY lower(trim(de))
            ORDER BY coalesce(enviado_el, fecha) DESC, id DESC) AS turno FROM correos
        ) WHERE turno=1 AND estado IN ('nuevo','borrador')"""):
        yield (f"correo:{c['id']}", "Nuevo correo en Casi Tú 3D",
               "Tienes un correo para revisar.", f"/panel/correos.html?correo={c['id']}", c["id"])


def enviar(datos: dict, titulo: str, cuerpo: str, url: str, evento: str):
    webpush(subscription_info=datos, data=json.dumps({"title": titulo, "body": cuerpo, "url": url, "tag": evento}),
            vapid_private_key=vapid, vapid_claims={"sub": "mailto:ayuda@casitu3d.com"},
            ttl=6 * 3600, timeout=12)


def revisar():
    hoy = datetime.now(ZoneInfo(config.ZONA_HORARIA)).date()
    with db.conectar() as con:
        dispositivos = con.execute("SELECT * FROM avisos_dispositivos").fetchall()
        if not dispositivos:
            return
        eventos = list(_eventos(con, hoy))
        enviados = {(r["endpoint"], r["evento"]) for r in con.execute("SELECT * FROM avisos_entregados")}
    for d in dispositivos:
        for evento, titulo, cuerpo, url, correo_id in eventos:
            if (correo_id and correo_id <= d["correo_desde"]) or (d["endpoint"], evento) in enviados:
                continue
            try:
                enviar(json.loads(d["datos"]), titulo, cuerpo, url, evento)
            except WebPushException as exc:
                if exc.response is not None and exc.response.status_code in (404, 410):
                    borrar(d["endpoint"], d["usuario"])
                else:
                    log.warning("El proveedor de avisos rechazó una entrega")
                break
            except Exception:
                log.warning("No se pudo entregar un aviso")
                break
            with db.conectar() as con:
                con.execute("""INSERT OR IGNORE INTO avisos_entregados SELECT ?, ?
                               WHERE EXISTS (SELECT 1 FROM avisos_dispositivos WHERE endpoint=?)""",
                            (d["endpoint"], evento, d["endpoint"]))
