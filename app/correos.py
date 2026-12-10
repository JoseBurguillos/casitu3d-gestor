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

from . import config, db, fechas, zoho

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
        if "adjuntos_ok" not in {r["name"] for r in con.execute("PRAGMA table_info(correos)")}:
            con.execute("ALTER TABLE correos ADD COLUMN adjuntos_ok INTEGER NOT NULL DEFAULT 0")   # ya descargados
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
              "pedido_id"]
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
def sincronizar() -> int:
    if not zoho.configurado():
        return 0
    cuenta = zoho.cuenta()
    propias = {d.lower() for d in cuenta["direcciones"]}
    with db.conectar() as con:
        conocidos = {r["externo_id"] for r in con.execute("SELECT externo_id FROM correos WHERE origen='zoho'")}
    nuevos = 0
    for m in zoho.listar(30):
        if str(m["messageId"]) in conocidos:
            continue
        remitente = html.unescape(m.get("fromAddress") or "").strip()
        if remitente.lower() in propias:
            continue                                   # correos que enviamos nosotros
        texto = zoho.texto_plano(zoho.contenido(m["folderId"], m["messageId"]))
        nombre, asunto = html.unescape(m.get("sender", "")), html.unescape(m.get("subject", ""))
        if remitente.lower() == "mailer@shopify.com" and (fs := formulario_shopify(texto)):
            remitente, nombre, texto = fs["de"], fs["de_nombre"] or nombre, fs["cuerpo"]
            asunto = f"Formulario web: {texto.splitlines()[0].replace('Motivo: ', '')}" if texto.startswith("Motivo:") else asunto
            if fs["pedido"]:
                texto = f"Número de pedido indicado: {fs['pedido']}\n" + texto
        recibido = datetime.fromtimestamp(int(m.get("receivedTime", 0)) / 1000).isoformat(timespec="minutes")
        destinatarios = html.unescape(m.get("toAddress") or "").lower()
        para = next((d for d in propias if d in destinatarios and d != cuenta["principal"]), cuenta["principal"])
        texto, historial = separar_cita(texto)
        cid = guardar({"origen": "zoho", "externo_id": str(m["messageId"]), "carpeta_id": str(m["folderId"]),
                       "de": remitente, "de_nombre": nombre, "para": para,
                       "asunto": asunto, "fecha": recibido, "cuerpo": texto[:20000], "historial": historial[:20000],
                       "pedido_id": buscar_pedido(remitente, asunto, texto)})
        if cid:
            nuevos += 1
            try:
                traer_adjuntos(cid)
            except Exception as e:
                log.warning("No se pudieron traer los adjuntos del correo %s: %s", cid, e)
            if ia_configurada():
                try:
                    preparar_borrador(cid)
                except Exception as e:
                    log.warning("No se pudo preparar el borrador del correo %s: %s", cid, e)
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
    if not c or c["adjuntos_ok"] or c["origen"] != "zoho" or not zoho.configurado():
        return
    for a in zoho.adjuntos(c["carpeta_id"], c["externo_id"]):
        nombre = a.get("attachmentName") or "adjunto"
        if _tipo(nombre) == "application/octet-stream" or int(a.get("attachmentSize") or 0) > MAX_ADJUNTO:
            continue                                     # solo imágenes y PDF de tamaño razonable
        datos = zoho.descargar_adjunto(c["carpeta_id"], c["externo_id"], str(a["attachmentId"]))
        _guardar_adjunto(cid, "recibido", nombre, datos, pendiente=False)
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
    zoho.enviar(c["para"], c["de"], asunto, texto, archivos)
    with db.conectar() as con:
        con.execute("UPDATE adjuntos SET pendiente = 0 WHERE correo_id = ? AND pendiente = 1", (cid,))
    actualizar(cid, estado="enviado", borrador=texto, enviado_el=datetime.now().isoformat(timespec="minutes"),
               revisado_por=usuario)
    if c["pedido_id"]:
        db.anotar(c["pedido_id"], f"Respondido el correo «{c['asunto'][:60]}»", usuario)
    return obtener(cid)
