"""Servidor de Casi Tú 3D: panel interno para los socios y seguimiento público para el cliente.

Arrancar en local:  .venv/Scripts/python -m uvicorn app.main:app --reload
"""
import asyncio
import base64
import binascii
import json
import logging
import mimetypes
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import auth, config, correos, db, fases, fechas, gmail, meshy, shopify, zoho
from .fases import ENVIADO, IMPRIMIENDO, PINTANDO, POR_ENVIAR, POR_IMPRIMIR, REVISAR

log = logging.getLogger("casitu3d")
# Python no conoce estos formatos y los serviría como texto
for _ext, _tipo in ((".glb", "model/gltf-binary"), (".stl", "model/stl"), (".3mf", "model/3mf")):
    mimetypes.add_type(_tipo, _ext)
FASES = fases.NOMBRES
ESTATICOS = config.BASE / "static"


@asynccontextmanager
async def arranque(_app):
    db.iniciar()
    meshy.iniciar()
    correos.iniciar()
    # Usuario del taller definido en variables de Railway (PANEL_USUARIO y PANEL_CLAVE_HASH).
    if config.PANEL_USUARIO and config.PANEL_CLAVE_HASH:
        db.crear_usuario(config.PANEL_USUARIO, config.PANEL_NOMBRE, config.PANEL_CLAVE_HASH)
    # Al arrancar, trae lo que falte de Shopify y pone a cada pedido su "Preparar antes de".
    if shopify.configurado():
        try:
            nuevos, _, actualizados = shopify.importar_abiertos()
            log.info("Shopify al arrancar: %s pedidos nuevos, %s fechas actualizadas", nuevos, actualizados)
        except Exception:
            log.exception("No se pudo sincronizar con Shopify al arrancar")
    tarea = asyncio.create_task(revisar_correo_periodicamente()) if config.CORREOS_CADA_MIN > 0 else None
    yield
    if tarea:
        tarea.cancel()


async def revisar_correo_periodicamente():
    """Mira la bandeja de Zoho cada CORREOS_CADA_MIN minutos (150 por defecto) y prepara los borradores.
    Mientras espera no consume nada; la primera revisión es a los 5 minutos de arrancar."""
    espera = 5 * 60
    while True:
        await asyncio.sleep(espera)
        espera = config.CORREOS_CADA_MIN * 60
        if not correos.configurado():
            continue
        try:
            nuevos = await asyncio.to_thread(correos.sincronizar)
            log.info("Revisión automática del correo: %s nuevos", nuevos)
        except Exception:
            log.exception("Falló la revisión automática del correo")


app = FastAPI(title="Casi Tú 3D", lifespan=arranque, docs_url=None, redoc_url=None)
@app.middleware("http")
async def sin_copias_viejas(request: Request, call_next):
    """El navegador comprueba siempre si el panel o el seguimiento han cambiado (con etag no se
    vuelve a descargar si sigue igual), para que cada actualización se vea sin tener que borrar caché."""
    respuesta = await call_next(request)
    if request.url.path.startswith(("/panel", "/seguimiento")):
        respuesta.headers["Cache-Control"] = "no-cache"
    return respuesta


app.add_middleware(SessionMiddleware, secret_key=config.SECRET_KEY, https_only=config.PRODUCCION,
                   same_site="lax", max_age=30 * 86400, session_cookie="casitu3d")


# --- Sesión ---------------------------------------------------------------
def socio(request: Request) -> dict:
    s = request.session
    if not s.get("usuario") or s.get("exp", 0) < time.time():
        request.session.clear()
        raise HTTPException(401, "Inicia sesión")
    return {"usuario": s["usuario"], "nombre": s["nombre"]}


class Login(BaseModel):
    usuario: str = Field(max_length=60)
    clave: str = Field(max_length=200)
    recordar: bool = False


@app.post("/api/login")
def login(datos: Login, request: Request):
    ip = request.client.host if request.client else "?"
    if auth.bloqueado(ip):
        raise HTTPException(429, "Demasiados intentos. Espera unos minutos.")
    u = db.obtener_usuario(datos.usuario.strip())
    if not u or not auth.comprobar(datos.clave, u["hash"]):
        auth.fallo(ip)
        raise HTTPException(401, "Usuario o contraseña incorrectos.")
    auth.limpiar(ip)
    request.session.update(usuario=u["usuario"], nombre=u["nombre"],
                           exp=time.time() + (30 * 86400 if datos.recordar else 12 * 3600))
    return {"nombre": u["nombre"]}


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/api/yo")
def yo(u: dict = Depends(socio)):
    return u


# --- Pedidos (panel) ------------------------------------------------------
@app.get("/api/pedidos")
def pedidos(_: dict = Depends(socio)):
    return db.listar_pedidos()


class Cambio(BaseModel):
    fase: int | None = Field(default=None, ge=REVISAR, le=ENVIADO)
    oculto: bool | None = None
    modelo: Literal["generando", "revisar", "aprobado"] | None = None
    nota: str | None = Field(default=None, max_length=2000)
    seguimiento: str | None = Field(default=None, max_length=100)


@app.patch("/api/pedidos/{pedido_id}")
def cambiar_pedido(pedido_id: int, cambio: Cambio, u: dict = Depends(socio)):
    p = db.obtener_pedido(pedido_id)
    if not p:
        raise HTTPException(404, "Ese pedido no existe")
    c = cambio.model_dump(exclude_none=True)
    if "modelo" in c and not p["personalizado"]:
        raise HTTPException(400, "Los productos de catálogo tienen un modelo fijo: no se genera ni se cambia")
    notas = []
    if "fase" in c and c["fase"] != p["fase"]:
        if c["fase"] == REVISAR and not p["personalizado"]:
            raise HTTPException(400, "Los pedidos de catálogo no tienen modelo que revisar")
        if c["fase"] > REVISAR and p["modelo"] == "revisar":
            c["modelo"] = "aprobado"
            notas.append("Modelo aprobado")
        if c["fase"] < ENVIADO:
            c["oculto"] = False
            c["enviado_el"] = None
        else:
            c["enviado_el"] = date.today().isoformat()
        notas.append("Marcado como enviado" if c["fase"] == ENVIADO else f"Pasó a {FASES[c['fase']]}")
    if "oculto" in c and c["oculto"] != p["oculto"] and "fase" not in cambio.model_fields_set:
        notas.append("Entregado y ocultado" if c["oculto"] else "Vuelto a mostrar")
    if "nota" in c and c["nota"] != p["nota"]:
        notas.append("Nota actualizada")
    if "seguimiento" in c and c["seguimiento"] != p["seguimiento"]:
        notas.append(f"Número de seguimiento: {c['seguimiento']}")
    db.actualizar_pedido(pedido_id, c)
    for n in notas:
        db.anotar(pedido_id, n, u["nombre"])
    aviso = ""
    if c.get("fase") in (IMPRIMIENDO, PINTANDO) and c["fase"] != p["fase"]:
        # Mientras se genera/revisa el modelo no se toca Shopify; al imprimir pasa a "En curso".
        aviso = sincronizar_en_curso(pedido_id, c["fase"])
    elif c.get("fase") in (POR_ENVIAR, ENVIADO) or ("seguimiento" in c and p["fase"] == ENVIADO):
        aviso = sincronizar_shopify(pedido_id)
    return {**db.obtener_pedido(pedido_id), "aviso": aviso}


def sincronizar_en_curso(pedido_id: int, fase: int) -> str:
    """Imprimiendo / Pintando -> 'En curso' en Shopify. Si falla, no bloquea el panel."""
    p = db.obtener_pedido(pedido_id)
    if not p["shopify_id"] or p["shopify_enviado"] or not shopify.configurado():
        return ""
    try:
        shopify.reportar_fase(p["shopify_id"], fase)
    except Exception as e:
        log.warning("No se pudo poner En curso en Shopify el pedido %s: %s", pedido_id, e)
        return f"Guardado aquí, pero Shopify no se actualizó: {e}"
    return ""


def sincronizar_shopify(pedido_id: int) -> str:
    """Por enviar -> 'Preparado' en Shopify (sin avisar todavía al cliente).
    Enviado -> se añade el nº de seguimiento y Shopify manda al cliente el correo de envío."""
    p = db.obtener_pedido(pedido_id)
    if not p["shopify_id"] or p["fase"] < POR_ENVIAR:
        return ""
    if not shopify.configurado():
        return "" if p["shopify_enviado"] else "Shopify no está conectado: márcalo como Preparado en Shopify a mano."
    transportista, numero = db.ajustes()["transportista"], p["seguimiento"]
    try:
        if not p["shopify_enviado"]:
            avisar = p["fase"] == ENVIADO and bool(numero)
            fid = shopify.marcar_preparado(p["shopify_id"], numero, transportista, avisar=avisar)
            db.actualizar_pedido(pedido_id, {"shopify_enviado": 1, "shopify_fulfillment": fid,
                                             "shopify_seguimiento": numero if avisar else ""})
            db.anotar(pedido_id, "Marcado como Preparado en Shopify" + (" y avisado el cliente" if avisar else ""),
                      "Shopify")
        elif p["fase"] == ENVIADO and numero and numero != p["shopify_seguimiento"] and p["shopify_fulfillment"]:
            shopify.anadir_seguimiento(p["shopify_fulfillment"], numero, transportista)
            db.actualizar_pedido(pedido_id, {"shopify_seguimiento": numero})
            db.anotar(pedido_id, "Nº de seguimiento enviado al cliente desde Shopify", "Shopify")
    except Exception as e:
        log.exception("No se pudo actualizar Shopify para el pedido %s", pedido_id)
        db.anotar(pedido_id, "No se pudo actualizar Shopify", "Sistema")
        return f"Guardado aquí, pero Shopify dio un error: {e}. Puedes reintentarlo desde la ficha."
    return ""


class Caja(BaseModel):
    hecha: bool


@app.put("/api/pedidos/{pedido_id}/lineas/{linea_id}/caja")
def marcar_caja(pedido_id: int, linea_id: int, caja: Caja, u: dict = Depends(socio)):
    producto = db.marcar_caja(pedido_id, linea_id, caja.hecha)
    if producto is None:
        raise HTTPException(400, "Ese producto no lleva caja")
    db.anotar(pedido_id, f"Caja {'hecha' if caja.hecha else 'pendiente'}: {producto}", u["nombre"])
    return db.obtener_pedido(pedido_id)


@app.post("/api/pedidos/{pedido_id}/shopify-sincronizar")
def reintentar_shopify(pedido_id: int, _: dict = Depends(socio)):
    p = db.obtener_pedido(pedido_id)
    if not p or p["fase"] < POR_ENVIAR:
        raise HTTPException(400, "Solo se sincronizan con Shopify pedidos por enviar o enviados")
    aviso = sincronizar_shopify(pedido_id)
    if aviso:
        raise HTTPException(502, aviso)
    return db.obtener_pedido(pedido_id)


# --- Ajustes --------------------------------------------------------------
class Ajustes(BaseModel):
    plazo_min: int = Field(ge=1, le=90)
    plazo_max: int = Field(ge=1, le=90)
    transporte_min: int = Field(ge=0, le=30)
    transporte_max: int = Field(ge=0, le=30)
    transportista: str = Field(max_length=60)


@app.get("/api/ajustes")
def ver_ajustes(_: dict = Depends(socio)):
    return db.ajustes()


@app.put("/api/ajustes")
def cambiar_ajustes(a: Ajustes, _: dict = Depends(socio)):
    if a.plazo_min > a.plazo_max or a.transporte_min > a.transporte_max:
        raise HTTPException(400, "El mínimo no puede ser mayor que el máximo")
    db.guardar_ajustes(a.model_dump())
    return db.ajustes()


# --- Shopify --------------------------------------------------------------
@app.post("/webhooks/shopify")
async def webhook_shopify(request: Request, tareas: BackgroundTasks):
    cuerpo = await request.body()
    if not shopify.firma_valida(cuerpo, request.headers.get("X-Shopify-Hmac-Sha256")):
        raise HTTPException(401, "Firma no válida")
    tema = request.headers.get("X-Shopify-Topic", "")
    o = json.loads(cuerpo)
    try:
        if tema == "orders/create" and not o.get("cancelled_at"):
            pedido, lineas = shopify.desde_webhook(o)
            shopify.aplicar_fecha_shopify(pedido, shopify.consultar_preparar_antes(pedido["shopify_id"]))
            if shopify.guardar(pedido, lineas, origen="Pedido recibido de Shopify") and pedido["personalizado"]:
                tareas.add_task(bocetos_automaticos, pedido["id"])
        elif tema == "orders/cancelled":
            shopify.marcar_cancelado(o)
    except Exception:
        log.exception("No se pudo procesar el webhook %s del pedido %s", tema, o.get("name"))
        raise HTTPException(500, "Error procesando el pedido")   # Shopify lo reintentará
    return {"ok": True}


@app.get("/api/shopify/estado")
def estado_shopify(_: dict = Depends(socio)):
    return {"configurado": shopify.configurado(), "tienda": config.SHOPIFY_TIENDA}


@app.post("/api/shopify/importar")
def importar_shopify(_: dict = Depends(socio)):
    if not shopify.configurado():
        raise HTTPException(400, "Shopify todavía no está conectado")
    try:
        nuevos, vistos, actualizados = shopify.importar_abiertos()
    except Exception as e:
        log.exception("Fallo al importar de Shopify")
        raise HTTPException(502, f"No se pudo hablar con Shopify: {e}")
    return {"nuevos": nuevos, "abiertos": vistos, "fechas": actualizados}


# --- Meshy: boceto, cambios y modelo 3D ---------------------------------------
def bocetos_automaticos(pedido_id: int):
    """Al entrar un pedido personalizado, Meshy empieza el boceto de cada figura con foto."""
    if not (meshy.configurado() and config.MESHY_AUTO):
        return
    p = db.obtener_pedido(pedido_id)
    for l in p["lineas"]:
        if l["personalizada"] and meshy.fotos_cliente(l):
            try:
                meshy.generar_boceto(pedido_id, l)
                db.anotar(pedido_id, f"Meshy empezó el boceto de {l['producto']}", "Meshy")
            except Exception as e:
                log.warning("No se pudo empezar el boceto del pedido %s: %s", pedido_id, e)
                db.anotar(pedido_id, f"No se pudo empezar el boceto: {e}", "Meshy")
    _resumen_modelo(pedido_id)


def _resumen_modelo(pedido_id: int):
    p = db.obtener_pedido(pedido_id)
    estado = meshy.resumen(pedido_id)
    if estado and p["fase"] == REVISAR and p["modelo"] != estado:
        db.actualizar_pedido(pedido_id, {"modelo": estado})


def _linea_personalizada(pedido_id: int, linea_id: int) -> tuple[dict, dict]:
    if not meshy.configurado():
        raise HTTPException(400, "Meshy todavía no está conectado (falta MESHY_API_KEY)")
    p = db.obtener_pedido(pedido_id)
    l = next((x for x in (p or {}).get("lineas", []) if x["id"] == linea_id), None)
    if not l:
        raise HTTPException(404, "Ese producto no existe en el pedido")
    if not l["personalizada"]:
        raise HTTPException(400, "Los productos de catálogo tienen un modelo fijo: no se genera")
    return p, l


def _meshy(accion, pedido_id: int, texto: str, usuario: str):
    try:
        accion()
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        log.exception("Error de Meshy en el pedido %s", pedido_id)
        raise HTTPException(502, f"Meshy dio un error: {e}")
    db.anotar(pedido_id, texto, usuario)
    _resumen_modelo(pedido_id)
    return {"modelos": meshy.listar(pedido_id), "pedido": db.obtener_pedido(pedido_id)}


class OpcionesMeshy(BaseModel):
    ai_model: str | None = None     # para probar otro modelo de Meshy sin cambiar el de por defecto


def _modelo_permitido(op, permitidos) -> str | None:
    m = getattr(op, "ai_model", None)
    if m and m not in permitidos:
        raise HTTPException(400, f"Modelo de Meshy no permitido: {m}")
    return m


@app.get("/api/pedidos/{pedido_id}/modelos")
def modelos(pedido_id: int, _: dict = Depends(socio)):
    if meshy.configurado():
        meshy.actualizar_pendientes(pedido_id)
        _resumen_modelo(pedido_id)
    return {"modelos": [{**m, "filamentos": meshy.filamentos(m)} for m in meshy.listar(pedido_id)],
            "configurado": meshy.configurado(), "pedido": db.obtener_pedido(pedido_id)}


@app.post("/api/pedidos/{pedido_id}/lineas/{linea_id}/boceto")
def boceto(pedido_id: int, linea_id: int, op: OpcionesMeshy | None = None, u: dict = Depends(socio)):
    p, l = _linea_personalizada(pedido_id, linea_id)
    m = _modelo_permitido(op, meshy.MODELOS_IMAGEN)
    return _meshy(lambda: meshy.generar_boceto(pedido_id, l, m), pedido_id,
                  f"Boceto pedido a Meshy: {l['producto']}", u["nombre"])


class PeticionCambio(BaseModel):
    instrucciones: str = Field(min_length=3, max_length=600)
    ai_model: str | None = None


@app.post("/api/pedidos/{pedido_id}/lineas/{linea_id}/cambio")
def cambio_boceto(pedido_id: int, linea_id: int, pc: PeticionCambio, u: dict = Depends(socio)):
    _linea_personalizada(pedido_id, linea_id)
    m = _modelo_permitido(pc, meshy.MODELOS_IMAGEN)
    return _meshy(lambda: meshy.pedir_cambio(pedido_id, linea_id, pc.instrucciones.strip(), m), pedido_id,
                  f"Cambio pedido al boceto: {pc.instrucciones.strip()}", u["nombre"])


@app.post("/api/pedidos/{pedido_id}/lineas/{linea_id}/modelo3d")
def modelo3d(pedido_id: int, linea_id: int, op: OpcionesMeshy | None = None, u: dict = Depends(socio)):
    _, l = _linea_personalizada(pedido_id, linea_id)
    m = _modelo_permitido(op, meshy.MODELOS_3D)
    return _meshy(lambda: meshy.crear_modelo(pedido_id, linea_id, m), pedido_id,
                  f"Boceto aprobado: Meshy crea el modelo 3D de {l['producto']}", u["nombre"])


@app.get("/api/modelos/{mid}/{cual}")
def archivo_modelo(mid: int, cual: Literal["archivo", "miniatura", "extra", "mf3", "color"], descargar: bool = False,
                   _: dict = Depends(socio)):
    """color = 3MF pintado con nuestros filamentos para Bambu Studio (se crea la primera vez a partir del GLB)."""
    m = meshy.obtener(mid)
    nombre = (m or {}).get("archivo" if cual == "color" else cual)
    if not nombre or not (meshy.CARPETA / nombre).exists():
        raise HTTPException(404, "Archivo no disponible")
    ruta = meshy.CARPETA / nombre
    if cual == "color":
        if m["tipo"] != "modelo":
            raise HTTPException(404, "Archivo no disponible")
        try:
            ruta = meshy.archivo_color(m)
        except Exception as e:
            log.exception("No se pudo crear el 3MF en color del modelo %s", mid)
            raise HTTPException(500, f"No se pudo preparar el archivo para imprimir en color: {e}")
    return FileResponse(ruta, filename=ruta.name if descargar else None)


@app.get("/api/meshy/saldo")
def saldo_meshy(_: dict = Depends(socio)):
    if not meshy.configurado():
        return {"configurado": False}
    try:
        return {"configurado": True, **meshy.saldo()}
    except Exception as e:
        raise HTTPException(502, f"No se pudo consultar Meshy: {e}")


# --- Correos: bandeja unificada y borradores con IA ------------------------------
def _correo(cid: int) -> dict:
    c = correos.obtener(cid)
    if not c:
        raise HTTPException(404, "Ese correo no existe")
    try:
        correos.traer_adjuntos(cid)          # los correos que entraron antes de esta función
    except Exception as e:
        log.warning("No se pudieron traer los adjuntos del correo %s: %s", cid, e)
    c["adjuntos"] = correos.listar_adjuntos(cid)
    if c["pedido_id"]:
        p = db.obtener_pedido(c["pedido_id"])
        c["pedido"] = {"id": p["id"], "cliente": f"{p['nombre']} {p['apellidos']}".strip(), "fase": p["fase"],
                       "fase_nombre": FASES[p["fase"]], "envio_hasta": p["envio_hasta"]} if p else None
    return c


@app.get("/api/correos")
def lista_correos(estado: str | None = None, _: dict = Depends(socio)):
    return {"correos": correos.listar(estado), "zoho": zoho.configurado(), "gmail": gmail.configurado(),
            "ia": correos.ia_configurada()}


@app.post("/api/correos/sincronizar")
def sincronizar_correos(_: dict = Depends(socio)):
    if not correos.configurado():
        raise HTTPException(400, "Ni Zoho ni Gmail están conectados")
    try:
        nuevos = correos.sincronizar()
    except Exception as e:
        log.exception("Fallo al traer correos")
        raise HTTPException(502, f"No se pudo traer el correo: {e}")
    return {"nuevos": nuevos}


@app.get("/api/correos/{cid}")
def ver_correo(cid: int, _: dict = Depends(socio)):
    return _correo(cid)


@app.post("/api/correos/{cid}/borrador")
def regenerar_borrador(cid: int, _: dict = Depends(socio)):
    if not correos.ia_configurada():
        raise HTTPException(400, "Falta la clave de la IA (ANTHROPIC_API_KEY)")
    _correo(cid)
    try:
        correos.preparar_borrador(cid)
    except Exception as e:
        log.exception("Fallo al preparar el borrador %s", cid)
        raise HTTPException(502, f"La IA no pudo preparar el borrador: {e}")
    return _correo(cid)


class TextoCorreo(BaseModel):
    texto: str = Field(min_length=2, max_length=20000)


@app.put("/api/correos/{cid}/borrador")
def guardar_borrador(cid: int, t: TextoCorreo, _: dict = Depends(socio)):
    _correo(cid)
    correos.actualizar(cid, borrador=t.texto)
    return _correo(cid)


@app.post("/api/correos/{cid}/enviar")
def enviar_correo(cid: int, t: TextoCorreo, u: dict = Depends(socio)):
    _correo(cid)
    try:
        correos.enviar(cid, t.texto.strip(), u["nombre"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        log.exception("Fallo al enviar el correo %s", cid)
        raise HTTPException(502, f"Zoho no pudo enviarlo: {e}")
    return _correo(cid)


class Adjunto(BaseModel):
    nombre: str = Field(min_length=1, max_length=200)
    datos: str = Field(max_length=21_000_000)          # base64 de hasta 15 MB


@app.post("/api/correos/{cid}/adjuntos")
def adjuntar(cid: int, a: Adjunto, _: dict = Depends(socio)):
    _correo(cid)
    try:
        datos = base64.b64decode(a.datos.split(",", 1)[-1], validate=True)
        correos.preparar_adjunto(cid, a.nombre, datos)
    except (ValueError, binascii.Error) as e:
        raise HTTPException(400, str(e) or "Archivo no válido")
    return _correo(cid)


@app.delete("/api/correos/{cid}/adjuntos/{aid}")
def quitar_adjunto(cid: int, aid: int, _: dict = Depends(socio)):
    try:
        correos.quitar_adjunto(cid, aid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return _correo(cid)


@app.get("/api/adjuntos/{aid}")
def ver_adjunto(aid: int, descargar: bool = False, _: dict = Depends(socio)):
    a = correos.obtener_adjunto(aid)
    if not a or not (correos.CARPETA / a["archivo"]).exists():
        raise HTTPException(404, "Adjunto no disponible")
    return FileResponse(correos.CARPETA / a["archivo"], media_type=a["tipo"],
                        filename=a["nombre"] if descargar else None)


@app.post("/api/correos/{cid}/descartar")
def descartar_correo(cid: int, u: dict = Depends(socio)):
    _correo(cid)
    correos.actualizar(cid, estado="descartado", revisado_por=u["nombre"])
    return _correo(cid)


# --- Seguimiento público --------------------------------------------------
PASOS_CLIENTE = ["Pedido recibido", "Diseñando tu figura", "Imprimiendo", "Pintando", "Preparando el envío", "Enviado"]


def vista_cliente(p: dict, hoy: date | None = None) -> dict:
    """Lo único que ve el cliente: nombre de pila, lo que pidió, en qué paso va y las fechas.
    Nunca apellidos, email, dirección ni fotos."""
    hoy = hoy or date.today()
    a = db.ajustes()
    pasos = PASOS_CLIENTE if p["personalizado"] else [x for x in PASOS_CLIENTE if x != "Diseñando tu figura"]
    actual = fases.PASO_CLIENTE[p["fase"]]
    if p["fase"] == POR_IMPRIMIR and p["personalizado"]:
        actual = "Diseñando tu figura"        # modelo aprobado, esperando turno de impresión
    i = pasos.index(actual)
    est = fechas.estimacion(p["fase"], date.fromisoformat(p["envio_desde"]), date.fromisoformat(p["envio_hasta"]),
                            date.fromisoformat(p["enviado_el"]) if p["enviado_el"] else None,
                            hoy, int(a["transporte_min"]), int(a["transporte_max"]))
    return {
        "numero": p["id"],
        "nombre": (p["nombre"] or "").split(" ")[0],
        "productos": [{"producto": l["producto"], "variante": l["variante"], "cantidad": l["cantidad"]}
                      for l in p["lineas"]],
        "pasos": [{"nombre": n, "estado": "hecho" if k < i else "actual" if k == i else "pendiente"}
                  for k, n in enumerate(pasos)],
        "enviado": p["fase"] == ENVIADO,
        "envio": {"desde": est["envio_desde"].isoformat(), "hasta": est["envio_hasta"].isoformat()},
        "llegada": {"desde": est["llegada_desde"].isoformat(), "hasta": est["llegada_hasta"].isoformat()},
        "transportista": a["transportista"] if p["fase"] == ENVIADO else "",
        "seguimiento": p["seguimiento"] if p["fase"] == ENVIADO else "",
    }


@app.get("/api/seguimiento/{numero}")
def seguimiento(numero: str):
    n = numero.strip().lstrip("#")
    p = db.obtener_pedido(int(n)) if n.isdigit() else None
    if not p:
        raise HTTPException(404, "No encontramos ningún pedido con ese número")
    return vista_cliente(p)


@app.get("/seguimiento")
@app.get("/seguimiento/{numero}")
def pagina_seguimiento(numero: str = ""):
    return FileResponse(ESTATICOS / "seguimiento.html")


# --- Páginas --------------------------------------------------------------
@app.get("/salud")
def salud():
    return {"ok": True}


@app.get("/")
def inicio():
    return RedirectResponse("/panel/")


app.mount("/marca", StaticFiles(directory=ESTATICOS / "marca"), name="marca")
app.mount("/panel", StaticFiles(directory=ESTATICOS / "panel", html=True), name="panel")
