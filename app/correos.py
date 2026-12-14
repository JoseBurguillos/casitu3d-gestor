"""Bandeja unificada de correos con borradores preparados por IA.

La IA (Claude Haiku) solo PREPARA la respuesta. Nada se envía hasta que alguien del taller
pulsa "Enviar" en el panel.
"""
import html
import json
import logging
import re
from pathlib import Path
from datetime import date, datetime

import anthropic

from . import config, db, fechas, gmail, zoho

log = logging.getLogger("casitu3d.correos")
CONOCIMIENTO = config.BASE / "conocimiento.md"
CATEGORIAS = ["estado_pedido", "plazos", "cambio_diseno", "cancelacion", "queja", "factura", "otro"]
DELICADAS = {"cancelacion", "queja", "factura"}

ESQUEMA = """
CREATE TABLE IF NOT EXISTS correos (
    id INTEGER PRIMARY KEY,
    origen TEXT NOT NULL,                -- zoho | gmail
    externo_id TEXT NOT NULL,            -- id del mensaje en el proveedor
    carpeta_id TEXT DEFAULT '',
    de TEXT NOT NULL,                    -- dirección del remitente
    de_nombre TEXT DEFAULT '',
    para TEXT DEFAULT '',                -- dirección por la que entró (ayuda@, pedidos@…)
    asunto TEXT DEFAULT '',
    fecha TEXT NOT NULL,
    cuerpo TEXT DEFAULT '',              -- solo lo que escribe ahora el cliente
    historial TEXT DEFAULT '',           -- la conversación anterior que cita debajo
    pedido_id INTEGER,
    categoria TEXT DEFAULT '',
    urgente INTEGER NOT NULL DEFAULT 0,
    estado TEXT NOT NULL DEFAULT 'nuevo',  -- nuevo | borrador | enviado | descartado
    borrador TEXT DEFAULT '',
    nota_ia TEXT DEFAULT '',             -- por qué lo marca como delicado, qué comprobar
    enviado_el TEXT,
    revisado_por TEXT DEFAULT '',
    UNIQUE (origen, externo_id)
);
CREATE TABLE IF NOT EXISTS adjuntos (
    id INTEGER PRIMARY KEY,
    correo_id INTEGER NOT NULL REFERENCES correos(id) ON DELETE CASCADE,
    sentido TEXT NOT NULL,               -- recibido | enviado
    nombre TEXT NOT NULL,
    tipo TEXT DEFAULT '',
    tamano INTEGER DEFAULT 0,
    archivo TEXT DEFAULT '',             -- guardado en DATOS/correos
    pendiente INTEGER NOT NULL DEFAULT 0 -- foto preparada para la próxima respuesta, aún sin enviar
);
"""
CARPETA = config.DATOS / "correos"
MAX_ADJUNTO = 15 * 1024 * 1024
TIPOS_IMAGEN = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp",
                ".gif": "image/gif", ".heic": "image/heic", ".pdf": "application/pdf"}


def iniciar():
    with db.conectar() as con:
        con.executescript(ESQUEMA)
        if "ref_mensaje" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            con.execute("ALTER TABLE correos ADD COLUMN ref_mensaje TEXT DEFAULT ''")   # Message-ID, para responder en el hilo
        if "adjuntos_ok" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            con.execute("ALTER TABLE correos ADD COLUMN adjuntos_ok INTEGER NOT NULL DEFAULT 0")   # ya descargados
        if "hilo" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            con.execute("ALTER TABLE correos ADD COLUMN hilo TEXT DEFAULT ''")   # conversación de Zoho (threadId)
        if "respondido_fuera" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            # fecha de nuestra respuesta enviada fuera del gestor (web o móvil de Zoho/Gmail); el estado no cambia
            con.execute("ALTER TABLE correos ADD COLUMN respondido_fuera TEXT DEFAULT ''")
        if "historial" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            con.execute("ALTER TABLE correos ADD COLUMN historial TEXT DEFAULT ''")
            for r in con.execute("SELECT id, cuerpo FROM correos").fetchall():   # separar los ya guardados
                nuevo, citado = separar_cita(r["cuerpo"] or "")
                con.execute("UPDATE correos SET cuerpo = ?, historial = ? WHERE id = ?", (nuevo, citado, r["id"]))


# Líneas con las que los programas de correo empiezan la conversación citada.
_CITA = re.compile(
    r"^\s*(?:"
    r"(?:El|On)\s[^\n]{0,250}?(?:\n[^\n]{0,250}?)?(?:escribi[óo]|wrote)\s*:"     # El sáb, 5 dic …, X escribió:
    r"|-{2,}\s*(?:Original Message|Mensaje original|Forwarded message|Mensaje reenviado)[^\n]*"
    r"|(?:De|From):\s[^\n]+\n\s*(?:Para|To|Enviado|Sent|Fecha|Date):"
    r"|>[^\n]*"
    r")", re.IGNORECASE | re.MULTILINE)


def separar_cita(texto: str) -> tuple[str, str]:
    """Separa lo que escribe ahora el remitente de la conversación anterior que cita debajo."""
    m = _CITA.search(texto)
    if not m or not texto[:m.start()].strip():
        return texto.strip(), ""
    return texto[:m.start()].strip(), texto[m.start():].strip()


def ia_configurada() -> bool:
    return bool(config.ANTHROPIC_API_KEY)


# --- Base de datos ------------------------------------------------------------
def listar(estado: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM correos", ()
    if estado:
        sql, args = sql + " WHERE estado = ?", (estado,)
    with db.conectar() as con:
        return [dict(r) for r in con.execute(sql + " ORDER BY fecha DESC", args)]


def obtener(cid: int) -> dict | None:
    with db.conectar() as con:
        r = con.execute("SELECT * FROM correos WHERE id = ?", (cid,)).fetchone()
        return dict(r) if r else None


def actualizar(cid: int, **campos):
    with db.conectar() as con:
        con.execute(f"UPDATE correos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), cid))


def guardar(c: dict) -> int | None:
    """Guarda un correo nuevo; devuelve su id, o None si ya estaba."""
    campos = ["origen", "externo_id", "carpeta_id", "de", "de_nombre", "para", "asunto", "fecha", "cuerpo", "historial",
              "pedido_id", "ref_mensaje", "hilo"]
    with db.conectar() as con:
        cur = con.execute(f"INSERT OR IGNORE INTO correos ({', '.join(campos)}) VALUES ({', '.join('?' * len(campos))})",
                          [c.get(k) for k in campos])
        return cur.lastrowid if cur.rowcount else None


# --- Vincular con el pedido -----------------------------------------------------
def buscar_pedido(remitente: str, asunto: str, cuerpo: str) -> int | None:
    for n in re.findall(r"#?\b(1\d{3,4})\b", f"{asunto} {cuerpo}"):
        if db.existe_pedido(int(n)):
            return int(n)
    with db.conectar() as con:
        r = con.execute("SELECT id FROM pedidos WHERE lower(email) = lower(?) ORDER BY creado DESC LIMIT 1",
                        (remitente,)).fetchone()
        return r["id"] if r else None


# --- Formulario de contacto de la tienda -------------------------------------------
def formulario_shopify(texto: str) -> dict | None:
    """Los mensajes del formulario de casitu3d.com llegan desde mailer@shopify.com con los datos dentro.
    Devuelve el remitente real (nombre y correo del cliente), el número de pedido y el mensaje."""
    campos = {}
    actual = None
    for linea in texto.splitlines():
        l = linea.strip()
        if not l:
            continue
        if l.endswith(":") and len(l) < 40:
            actual = l[:-1].strip().lower()
            campos[actual] = []
        elif actual:
            campos[actual].append(l)
    valor = lambda *claves: next((" ".join(campos[k]).strip() for k in claves if campos.get(k)), "")
    correo = valor("correo electrónico", "correo electronico", "email", "e-mail")
    if "@" not in correo:
        return None
    motivo, mensaje = valor("motivo", "asunto"), "\n".join(campos.get("mensaje", []) or campos.get("message", []))
    return {"de": correo, "de_nombre": valor("name", "nombre"), "pedido": valor("numero de pedido", "número de pedido"),
            "cuerpo": (f"Motivo: {motivo}\n\n" if motivo else "") + (mensaje or texto)}


# --- Traer correos de Zoho --------------------------------------------------------
def configurado() -> bool:
    return zoho.configurado() or gmail.configurado()


def _limpiar(remitente: str, nombre: str, asunto: str, texto: str) -> tuple[str, str, str, str]:
    """Formulario de la tienda -> cliente real; devuelve (remitente, nombre, asunto, texto)."""
    if remitente.lower() == "mailer@shopify.com" and (fs := formulario_shopify(texto)):
        remitente, nombre, texto = fs["de"], fs["de_nombre"] or nombre, fs["cuerpo"]
        if texto.startswith("Motivo:"):
            asunto = f"Formulario web: {texto.splitlines()[0].replace('Motivo: ', '')}"
        if fs["pedido"]:
            texto = f"Número de pedido indicado: {fs['pedido']}\n" + texto
    return remitente, nombre, asunto, texto


def _tras_guardar(cid: int | None) -> int:
    if not cid:
        return 0
    try:
        traer_adjuntos(cid)
    except Exception as e:
        log.warning("No se pudieron traer los adjuntos del correo %s: %s", cid, e)
    if ia_configurada():
        try:
            preparar_borrador(cid)
        except Exception as e:
            log.warning("No se pudo preparar el borrador del correo %s: %s", cid, e)
    return 1


def sincronizar() -> int:
    nuevos = 0
    if zoho.configurado():
        nuevos += _sincronizar_zoho()
    if gmail.configurado():
        nuevos += _sincronizar_gmail()
    try:
        marcar_respondidos_fuera()
    except Exception as e:
        log.warning("No se pudo comprobar qué correos se respondieron fuera del gestor: %s", e)
    return nuevos


# --- Respondidos fuera del gestor ---------------------------------------------------
def _asunto_base(asunto: str) -> str:
    """'RE: Re: Mi pedido' -> 'mi pedido', para reconocer la respuesta por el asunto."""
    return re.sub(r"^\s*((re|rv|fw|fwd|aw)\s*:\s*)+", "", html.unescape(asunto or ""), flags=re.IGNORECASE).strip().lower()


def _ms(fecha: str) -> int:
    return int(datetime.fromisoformat(fecha).timestamp() * 1000)


def _cuando(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).isoformat(timespec="minutes")


def _sin_responder(origen: str) -> list[dict]:
    """Correos por revisar de los últimos 60 días (los más viejos ya no se miran)."""
    limite = datetime.fromtimestamp(datetime.now().timestamp() - 60 * 86400).isoformat(timespec="minutes")
    with db.conectar() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM correos WHERE origen = ? AND estado IN ('nuevo', 'borrador') "
            "AND COALESCE(respondido_fuera, '') = '' AND fecha >= ?", (origen, limite))]


def _respuesta_zoho(c: dict, enviados: list[dict], propias: set[str]) -> int | None:
    """Fecha (ms) de un correo nuestro posterior al del cliente: en su conversación, o dirigido a él con su asunto."""
    desde = _ms(c["fecha"])
    if c.get("hilo"):
        mensajes = zoho.hilo(c["hilo"])
        cliente = next((m for m in mensajes if str(m.get("messageId")) == c["externo_id"]), None)
        desde = int(cliente["receivedTime"]) if cliente else desde
        for m in mensajes:
            if html.unescape(m.get("fromAddress") or "").lower() in propias and int(m.get("receivedTime") or 0) > desde:
                return int(m["receivedTime"])
    for m in enviados:
        if (c["de"].lower() in html.unescape(m.get("toAddress") or "").lower() and int(m.get("receivedTime") or 0) > desde
                and _asunto_base(m.get("subject")) == _asunto_base(c["asunto"])):
            return int(m["receivedTime"])
    return None


def _respuesta_gmail(c: dict) -> int | None:
    """Fecha (ms) de un mensaje con la etiqueta SENT en la conversación, posterior al del cliente."""
    if not c["carpeta_id"]:
        return None
    mensajes = gmail.hilo(c["carpeta_id"])
    cliente = next((m for m in mensajes if m["id"] == c["externo_id"]), None)
    desde = cliente["fecha_ms"] if cliente else _ms(c["fecha"])
    return next((m["fecha_ms"] for m in mensajes if m["enviado"] and m["fecha_ms"] > desde), None)


def marcar_respondidos_fuera() -> int:
    """Marca los correos por revisar a los que ya respondimos desde la web o el móvil de Zoho o Gmail.
    Si el cliente vuelve a escribir después, ese correo nuevo sigue por revisar: nuestra respuesta es anterior."""
    marcados = 0
    if zoho.configurado() and (pendientes := _sin_responder("zoho")):
        propias = {d.lower() for d in zoho.cuenta()["direcciones"]}
        enviados = zoho.enviados(200)
        for c in pendientes:
            if ms := _respuesta_zoho(c, enviados, propias):
                actualizar(c["id"], respondido_fuera=_cuando(ms))
                marcados += 1
    if gmail.configurado():
        for c in _sin_responder("gmail"):
            if ms := _respuesta_gmail(c):
                actualizar(c["id"], respondido_fuera=_cuando(ms))
                marcados += 1
    return marcados


def _sincronizar_gmail() -> int:
    propia, nuevos = gmail.direccion().lower(), 0
    for m in gmail.listar(30):
        if m["de"].lower() == propia:
            continue
        texto = m["texto"] or zoho.texto_plano(m["html"])
        remitente, nombre, asunto, texto = _limpiar(m["de"], m["de_nombre"], m["asunto"], texto)
        texto, historial = separar_cita(texto)
        cid = guardar({"origen": "gmail", "externo_id": m["id"], "carpeta_id": m["hilo"], "ref_mensaje": m["message_id"],
                       "de": remitente, "de_nombre": nombre, "para": propia, "asunto": asunto,
                       "fecha": datetime.fromtimestamp(m["fecha_ms"] / 1000).isoformat(timespec="minutes"),
                       "cuerpo": texto[:20000], "historial": historial[:20000],
                       "pedido_id": buscar_pedido(remitente, asunto, texto)})
        nuevos += _tras_guardar(cid)
    return nuevos


def _sincronizar_zoho() -> int:
    propias = {d.lower() for d in zoho.cuenta()["direcciones"]}
    nuevos = 0
    for m in zoho.listar(30):
        remitente = html.unescape(m.get("fromAddress") or "").strip()
        if remitente.lower() in propias:
            continue                                   # correos que enviamos nosotros
        texto = zoho.texto_plano(zoho.contenido(m["folderId"], m["messageId"]))
        remitente, nombre, asunto, texto = _limpiar(remitente, html.unescape(m.get("sender", "")),
                                                    html.unescape(m.get("subject", "")), texto)
        recibido = datetime.fromtimestamp(int(m.get("receivedTime", 0)) / 1000).isoformat(timespec="minutes")
        destinatarios = html.unescape(m.get("toAddress") or "").lower()
        para = next((d for d in propias if d in destinatarios and d != zoho.cuenta()["principal"]), zoho.cuenta()["principal"])
        texto, historial = separar_cita(texto)
        cid = guardar({"origen": "zoho", "externo_id": str(m["messageId"]), "carpeta_id": str(m["folderId"]),
                       "hilo": str(m.get("threadId") or ""), "de": remitente, "de_nombre": nombre, "para": para,
                       "asunto": asunto, "fecha": recibido, "cuerpo": texto[:20000], "historial": historial[:20000],
                       "pedido_id": buscar_pedido(remitente, asunto, texto)})
        if not cid and m.get("threadId"):            # los guardados antes de tener la columna, o que ahora forman hilo
            with db.conectar() as con:
                con.execute("UPDATE correos SET hilo = ? WHERE origen = 'zoho' AND externo_id = ? AND COALESCE(hilo, '') = ''",
                            (str(m["threadId"]), str(m["messageId"])))
        nuevos += _tras_guardar(cid)
    return nuevos


# --- Borrador con IA ------------------------------------------------------------
def _contexto_pedido(pedido_id: int | None) -> str:
    if not pedido_id:
        return "No se ha encontrado ningún pedido asociado a este correo."
    from .main import vista_cliente           # misma información que ve el cliente
    v = vista_cliente(db.obtener_pedido(pedido_id))
    paso = next(s["nombre"] for s in v["pasos"] if s["estado"] == "actual")
    return (f"Pedido #{v['numero']} de {v['nombre']}. Productos: "
            + "; ".join(f"{x['producto']} ({x['variante'] or 'sin variante'})" for x in v["productos"])
            + f". Paso actual: {paso}. Sale entre {v['envio']['desde']} y {v['envio']['hasta']}; "
            f"llega entre {v['llegada']['desde']} y {v['llegada']['hasta']}."
            + (f" Enviado con {v['transportista']}, seguimiento {v['seguimiento']}." if v["enviado"] else "")
            + f" Enlace de seguimiento: https://produccion.casitu3d.com/seguimiento/{v['numero']}")


ESQUEMA_RESPUESTA = {
    "type": "object",
    "properties": {
        "categoria": {"type": "string", "enum": CATEGORIAS},
        "urgente": {"type": "boolean"},
        "nota_para_el_equipo": {"type": "string"},
        "borrador": {"type": "string"},
    },
    "required": ["categoria", "urgente", "nota_para_el_equipo", "borrador"],
    "additionalProperties": False,
}

INSTRUCCIONES = """Eres el asistente de atención al cliente de Casi Tú 3D. Preparas BORRADORES de respuesta que \
el equipo revisa antes de enviar; nunca se envían solos.
Reglas:
- Usa solo la información del negocio y del pedido que se te da. Si falta algo o pone [POR CONFIRMAR], no lo \
prometas: dilo en nota_para_el_equipo y en el borrador di que lo consultas y respondes en breve.
- Nunca confirmes cancelaciones, reembolsos, cambios de diseño ni descuentos: el borrador dice que el equipo lo \
revisa, y en nota_para_el_equipo explica qué tiene que hacer el equipo.
- Si hay pedido, incluye su enlace de seguimiento.
- urgente = true si hay queja, enfado, cancelación, pedido atrasado o fecha especial cercana.
- El borrador es solo el texto del correo, en español, sin asunto."""


def preparar_borrador(cid: int) -> dict:
    c = obtener(cid)
    cliente = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    r = cliente.messages.create(
        model=config.MODELO_CORREOS, max_tokens=4000,
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": ESQUEMA_RESPUESTA}},
        system=[{"type": "text", "text": INSTRUCCIONES + "\n\n# Información del negocio\n" + CONOCIMIENTO.read_text(encoding="utf-8"),
                 "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content":
                   f"Hoy es {date.today().isoformat()}.\n\n# Pedido\n{_contexto_pedido(c['pedido_id'])}\n\n"
                   f"# Correo recibido en {c['para']}\nDe: {c['de_nombre']} <{c['de']}>\nAsunto: {c['asunto']}\n\n"
                   f"## Mensaje nuevo (responde a esto)\n{c['cuerpo'][:8000]}"
                   + (f"\n\n## Conversación anterior citada (solo contexto; incluye lo que ya respondió el equipo)\n"
                      f"{c['historial'][:6000]}" if c.get("historial") else "")}])
    if r.stop_reason == "refusal":
        raise RuntimeError("La IA no quiso preparar este borrador")
    texto = next(b.text for b in r.content if b.type == "text")
    d = json.loads(texto)
    actualizar(cid, categoria=d["categoria"], urgente=int(d["urgente"] or d["categoria"] in DELICADAS),
               borrador=d["borrador"], nota_ia=d["nota_para_el_equipo"], estado="borrador")
    return obtener(cid)


# --- Enviar ----------------------------------------------------------------------
# --- Adjuntos (fotos) ------------------------------------------------------------
def _tipo(nombre: str) -> str:
    return TIPOS_IMAGEN.get(Path(nombre).suffix.lower(), "application/octet-stream")


def _nombre_seguro(nombre: str) -> str:
    limpio = re.sub(r"[^\w.\- ]", "_", Path(nombre).name).strip() or "archivo"
    return limpio[-120:]


def listar_adjuntos(cid: int) -> list[dict]:
    with db.conectar() as con:
        return [dict(r) for r in con.execute("SELECT id, sentido, nombre, tipo, tamano, pendiente FROM adjuntos "
                                             "WHERE correo_id = ? ORDER BY id", (cid,))]


def obtener_adjunto(aid: int) -> dict | None:
    with db.conectar() as con:
        r = con.execute("SELECT * FROM adjuntos WHERE id = ?", (aid,)).fetchone()
        return dict(r) if r else None


def _guardar_adjunto(cid: int, sentido: str, nombre: str, datos: bytes, pendiente: bool) -> int:
    CARPETA.mkdir(parents=True, exist_ok=True)
    with db.conectar() as con:
        cur = con.execute("INSERT INTO adjuntos (correo_id, sentido, nombre, tipo, tamano, pendiente) VALUES (?, ?, ?, ?, ?, ?)",
                          (cid, sentido, _nombre_seguro(nombre), _tipo(nombre), len(datos), int(pendiente)))
        aid = cur.lastrowid
        archivo = f"{cid}-{aid}{Path(nombre).suffix.lower()[:6]}"
        (CARPETA / archivo).write_bytes(datos)
        con.execute("UPDATE adjuntos SET archivo = ? WHERE id = ?", (archivo, aid))
    return aid


def traer_adjuntos(cid: int):
    """Descarga de Zoho las fotos y PDFs que mandó el cliente (una sola vez por correo)."""
    c = obtener(cid)
    if not c or c["adjuntos_ok"]:
        return
    if c["origen"] == "zoho" and zoho.configurado():
        lista = [(a.get("attachmentName") or "adjunto", int(a.get("attachmentSize") or 0),
                  lambda a=a: zoho.descargar_adjunto(c["carpeta_id"], c["externo_id"], str(a["attachmentId"])))
                 for a in zoho.adjuntos(c["carpeta_id"], c["externo_id"])]
    elif c["origen"] == "gmail" and gmail.configurado():
        lista = [(a["nombre"], int(a["tamano"] or 0), lambda a=a: gmail.descargar_adjunto(c["externo_id"], a["id"]))
                 for a in gmail.mensaje(c["externo_id"])["adjuntos"]]
    else:
        return
    for nombre, tamano, descargar in lista:
        if _tipo(nombre) == "application/octet-stream" or tamano > MAX_ADJUNTO:
            continue                                     # solo imágenes y PDF de tamaño razonable
        _guardar_adjunto(cid, "recibido", nombre, descargar(), pendiente=False)
    actualizar(cid, adjuntos_ok=1)


def preparar_adjunto(cid: int, nombre: str, datos: bytes) -> int:
    if _tipo(nombre) == "application/octet-stream":
        raise ValueError("Solo se pueden adjuntar imágenes (JPG, PNG, WEBP, GIF, HEIC) o PDF")
    if len(datos) > MAX_ADJUNTO:
        raise ValueError("La foto pesa más de 15 MB")
    return _guardar_adjunto(cid, "enviado", nombre, datos, pendiente=True)


def quitar_adjunto(cid: int, aid: int):
    a = obtener_adjunto(aid)
    if not a or a["correo_id"] != cid or not a["pendiente"]:
        raise ValueError("Ese adjunto no se puede quitar")
    (CARPETA / a["archivo"]).unlink(missing_ok=True)
    with db.conectar() as con:
        con.execute("DELETE FROM adjuntos WHERE id = ?", (aid,))


def enviar(cid: int, texto: str, usuario: str) -> dict:
    c = obtener(cid)
    if c["estado"] == "enviado":
        raise ValueError("Este correo ya se respondió")
    asunto = c["asunto"] if c["asunto"].lower().startswith("re:") else f"Re: {c['asunto']}"
    pendientes = [a for a in listar_adjuntos(cid) if a["pendiente"]]
    archivos = [(a["nombre"], (CARPETA / obtener_adjunto(a["id"])["archivo"]).read_bytes()) for a in pendientes]
    if c["origen"] == "gmail":
        gmail.enviar(c["de"], asunto, texto, hilo=c["carpeta_id"], responde_a=c.get("ref_mensaje") or "",
                     archivos=[(n, d, _tipo(n)) for n, d in archivos])
    else:
        zoho.enviar(c["para"], c["de"], asunto, texto, archivos)
    with db.conectar() as con:
        con.execute("UPDATE adjuntos SET pendiente = 0 WHERE correo_id = ? AND pendiente = 1", (cid,))
    actualizar(cid, estado="enviado", borrador=texto, enviado_el=datetime.now().isoformat(timespec="minutes"),
               revisado_por=usuario)
    if c["pedido_id"]:
        db.anotar(c["pedido_id"], f"Respondido el correo «{c['asunto'][:60]}»", usuario)
    return obtener(cid)
