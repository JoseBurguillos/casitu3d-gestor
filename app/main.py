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
from datetime import date, datetime
from decimal import Decimal
from html import escape
from zoneinfo import ZoneInfo

import httpx
from typing import Literal

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import auth, avisos, config, correos, db, expedicion, fases, fechas, gmail, meshy, piezas, shopify, zoho
from .fases import ENVIADO, IMPRIMIENDO, PINTANDO, POR_ENVIAR, POR_IMPRIMIR, REVISAR

log = logging.getLogger("casitu3d")
# Python no conoce estos formatos y los serviría como texto
for _ext, _tipo in ((".glb", "model/gltf-binary"), (".stl", "model/stl"), (".3mf", "model/3mf")):
    mimetypes.add_type(_tipo, _ext)
FASES = fases.NOMBRES
ESTATICOS = config.BASE / "static"
WEB = config.RAIZ / "web" / "out"


@asynccontextmanager
async def arranque(_app):
    db.iniciar()
    meshy.iniciar()
    correos.iniciar()
    avisos.iniciar()
    expedicion.iniciar()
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
        try:
            corregidas = await asyncio.to_thread(shopify.recuperar_fechas_envio)
            logging.getLogger("uvicorn.error").info("Shopify: %s fechas originales de envío recuperadas", corregidas)
        except Exception:
            log.exception("No se pudieron recuperar las fechas originales de envío")
    tarea = asyncio.create_task(revisar_correo_periodicamente()) if config.CORREOS_CADA_MIN > 0 else None
    push = asyncio.create_task(revisar_avisos_periodicamente())
    try:
        yield
    finally:
        push.cancel()
        if tarea:
            tarea.cancel()


async def revisar_avisos_periodicamente():
    while True:
        await asyncio.sleep(60)
        try:
            await asyncio.to_thread(avisos.revisar)
        except Exception:
            log.exception("Falló la revisión de avisos del taller")


async def revisar_correo_periodicamente():
    """Mira las bandejas de Zoho y Gmail cada CORREOS_CADA_MIN minutos y prepara los borradores.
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
    if request.url.path.startswith("/api/"):
        respuesta.headers["Cache-Control"] = "private, no-store"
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


class Dispositivo(BaseModel):
    endpoint: str = Field(max_length=1800)


class ClavesPush(BaseModel):
    p256dh: str = Field(pattern=r"^[A-Za-z0-9_-]{87}={0,2}$")
    auth: str = Field(pattern=r"^[A-Za-z0-9_-]{22}={0,2}$")


class Suscripcion(Dispositivo):
    keys: ClavesPush


@app.get("/api/avisos/clave")
def clave_avisos(_: dict = Depends(socio)):
    return {"clave": avisos.publica}


@app.post("/api/avisos/estado")
def estado_avisos(d: Dispositivo, u: dict = Depends(socio)):
    return {"activo": avisos.suscrito(d.endpoint, u["usuario"])}


@app.put("/api/avisos/dispositivo")
def suscribir_avisos(d: Suscripcion, u: dict = Depends(socio)):
    try:
        valido = avisos.valido(d.endpoint)
    except ValueError:
        valido = False
    if not valido:
        raise HTTPException(422, "Servicio de avisos no compatible")
    avisos.suscribir(u["usuario"], d.model_dump())
    return {"ok": True}


@app.delete("/api/avisos/dispositivo")
def quitar_avisos(d: Dispositivo, u: dict = Depends(socio)):
    avisos.borrar(d.endpoint, u["usuario"])
    return {"ok": True}


@app.post("/api/avisos/prueba")
def probar_avisos(d: Suscripcion, u: dict = Depends(socio)):
    if not avisos.suscrito(d.endpoint, u["usuario"]):
        raise HTTPException(404, "Activa los avisos en este dispositivo primero")
    try:
        avisos.enviar(d.model_dump(), "Casi Tú 3D", "Los avisos del taller funcionan en este dispositivo.",
                     "/panel/tablero.html", "prueba")
    except Exception as e:
        raise HTTPException(502, "El navegador no pudo recibir el aviso de prueba") from e
    return {"ok": True}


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
    envio_hasta: date | None = None


@app.patch("/api/pedidos/{pedido_id}")
def cambiar_pedido(pedido_id: int, cambio: Cambio, u: dict = Depends(socio)):
    p = db.obtener_pedido(pedido_id)
    if not p:
        raise HTTPException(404, "Ese pedido no existe")
    c = cambio.model_dump(exclude_none=True)
    if "modelo" in c and not p["personalizado"]:
        raise HTTPException(400, "Los productos de catálogo tienen un modelo fijo: no se genera ni se cambia")
    notas = []
    if "envio_hasta" in c:
        limite = c["envio_hasta"].isoformat()
        c.update(envio_hasta=limite, envio_desde=min(p["envio_desde"], limite))
        if limite != p["envio_hasta"]:
            notas.append(f"Fecha límite del taller actualizada: {limite}")
            c["limite_manual"] = 1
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
            marca = datetime.now(ZoneInfo(config.ZONA_HORARIA)).date()
            if p["shopify_id"] and shopify.configurado():
                try:
                    gid = shopify.id_pedido(p["shopify_id"])
                    original = shopify.fechas_etiquetas([gid]).get(gid)
                    if original:
                        marca = min(marca, original)
                except (RuntimeError, ValueError, httpx.HTTPError):
                    log.warning("No se pudo consultar la fecha original de envío del pedido %s", pedido_id)
            c["enviado_el"] = marca.isoformat()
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
    elif c.get("fase", p["fase"]) == ENVIADO and ("fase" in c or "seguimiento" in c):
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
    """Sincroniza con Shopify un pedido que el taller ya ha marcado como enviado."""
    p = db.obtener_pedido(pedido_id)
    if not p["shopify_id"] or p["fase"] != ENVIADO:
        return ""
    if not shopify.configurado():
        return "" if p["shopify_enviado"] else "Shopify no está conectado: márcalo como Preparado en Shopify a mano."
    etiqueta = expedicion.obtener(pedido_id)
    transportista = (etiqueta or {}).get("transportista") or db.ajustes()["transportista"]
    numero = p["seguimiento"]
    try:
        if not p["shopify_enviado"]:
            avisar = bool(numero)
            fid = shopify.marcar_preparado(p["shopify_id"], numero, transportista, avisar=avisar)
            db.actualizar_pedido(pedido_id, {"shopify_enviado": 1, "shopify_fulfillment": fid,
                                             "shopify_seguimiento": numero if avisar else ""})
            db.anotar(pedido_id, "Marcado como Preparado en Shopify" + (" y avisado el cliente" if avisar else ""),
                      "Shopify")
        elif numero and numero != p["shopify_seguimiento"] and p["shopify_fulfillment"]:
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
    if not p or p["fase"] != ENVIADO:
        raise HTTPException(400, "Solo se sincroniza el envío de pedidos marcados como enviados")
    aviso = sincronizar_shopify(pedido_id)
    if aviso:
        raise HTTPException(502, aviso)
    return db.obtener_pedido(pedido_id)


class EstadoProducto(BaseModel):
    fase: int | None = Field(ge=POR_IMPRIMIR, le=POR_ENVIAR)


@app.put("/api/pedidos/{pedido_id}/lineas/{linea_id}/estado")
def estado_producto(pedido_id: int, linea_id: int, datos: EstadoProducto, u: dict = Depends(socio)):
    producto = db.cambiar_fase_producto(pedido_id, linea_id, datos.fase)
    if producto is None:
        raise HTTPException(404, "Ese producto no está en el pedido")
    estado = "Sigue la fase del pedido" if datos.fase is None else FASES[datos.fase]
    db.anotar(pedido_id, f"{producto}: {estado}", u["nombre"])
    return db.obtener_pedido(pedido_id)


def _pedido_existente(pedido_id):
    p = db.obtener_pedido(pedido_id)
    if not p:
        raise HTTPException(404, "Ese pedido no existe")
    return p


def _sincronizar_datos(p):
    orden, lineas = shopify.leer_pedido(p["shopify_id"])
    d = shopify._direccion(orden["shippingAddress"] or {})
    db.sincronizar_lineas(p["id"], lineas, completa=True)
    total = orden["currentTotalPriceSet"]["shopMoney"]
    db.actualizar_pedido(p["id"], {
        "direccion": d, "nombre": d.get("firstName", p["nombre"]), "apellidos": d.get("lastName", ""),
        "ciudad": d.get("city", ""), "email": orden["email"] or "", "total": float(total["amount"]),
        "oculto": bool(orden["cancelledAt"]) or p["oculto"],
        "personalizado": any(l["cantidad"] > 0 and db.es_personalizada(l["producto"], l["atributos"]) for l in lineas),
    })
    return db.obtener_pedido(p["id"]), orden


@app.get("/api/pedidos/{pedido_id}/detalle")
def detalle_pedido(pedido_id: int, _: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    permisos = set()
    aviso = ""
    if p["shopify_id"] and shopify.configurado():
        try:
            p, orden = _sincronizar_datos(p)
            p["finanzas"] = orden["displayFinancialStatus"]
            p["preparacion"] = orden["displayFulfillmentStatus"]
            permisos = shopify.permisos()
        except (RuntimeError, ValueError, httpx.HTTPError):
            aviso = "No se pudo consultar Shopify. Se muestran los datos guardados en el taller."
    return {"pedido": p, "permisos": sorted(permisos), "envios": expedicion.configurada(),
            "etiqueta": expedicion.obtener(pedido_id), "aviso": aviso}


@app.get("/api/pedidos/{pedido_id}/abrir-shopify")
def abrir_pedido_shopify(pedido_id: int, _: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    url = shopify.url_admin_pedido(p["shopify_id"]) if p["shopify_id"] else ""
    if not url:
        raise HTTPException(404, "Este pedido no tiene un enlace válido a Shopify")
    return RedirectResponse(url, status_code=302)


@app.get("/api/pedidos/{pedido_id}/etiquetas-shopify")
def ver_etiquetas_shopify(pedido_id: int, _: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    gid = p.get("shopify_id")
    datos = {"pedido_url": shopify.url_admin_pedido(gid) if gid else "",
             "sendcloud_preferente": expedicion.fuera_de_la_peninsula(p["direccion"]),
             "etiquetas": [], "aviso": ""}
    if shopify.configurado() and gid:
        try:
            datos["etiquetas"] = shopify.etiquetas_pedido(gid)
        except (ValueError, RuntimeError, httpx.HTTPError):
            datos["aviso"] = "No se pudieron consultar las etiquetas de Shopify en este momento."
    return datos


class DatosPedido(BaseModel):
    email: str = Field(max_length=254)
    direccion: dict[str, str] = Field(max_length=10)


@app.put("/api/pedidos/{pedido_id}/datos")
def editar_datos(pedido_id: int, datos: DatosPedido, u: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    d = {k: v.strip() for k, v in datos.direccion.items()}
    if not d.keys() <= set(shopify.DIRECCION_CAMPOS) or any(len(v) > 160 for v in d.values()):
        raise HTTPException(422, "Hay campos de dirección que Shopify no admite")
    if not all(d.get(k) for k in ("firstName", "address1", "city", "zip", "countryCode")):
        raise HTTPException(422, "Completa nombre, dirección, ciudad, código postal y país")
    d["countryCode"] = d["countryCode"].upper()
    if p["shopify_id"]:
        if not shopify.configurado():
            raise HTTPException(409, "Shopify no está conectado")
        try:
            shopify.actualizar_datos(p["shopify_id"], datos.email.strip(), d)
        except (RuntimeError, ValueError, httpx.HTTPError) as e:
            raise HTTPException(422, str(e)) from e
    db.actualizar_pedido(pedido_id, {"direccion": d, "nombre": d["firstName"], "apellidos": d.get("lastName", ""),
                                    "ciudad": d["city"], "email": datos.email.strip()})
    db.anotar(pedido_id, "Datos del pedido actualizados", u["nombre"])
    return db.obtener_pedido(pedido_id)


@app.get("/api/catalogo/variantes")
def variantes_catalogo(q: str, _: dict = Depends(socio)):
    if len(q.strip()) < 2 or len(q) > 70:
        return []
    try:
        return shopify.buscar_variantes(q.strip())
    except (RuntimeError, ValueError, httpx.HTTPError) as e:
        raise HTTPException(422, str(e)) from e


class VarianteNueva(BaseModel):
    variante: str = Field(pattern=r"^gid://shopify/ProductVariant/[0-9]+$")
    cantidad: int = Field(ge=1, le=100)


class EdicionLineas(BaseModel):
    cantidades: dict[int, int] = Field(max_length=50)
    nuevas: list[VarianteNueva] = Field(default_factory=list, max_length=20)


firma_edicion = URLSafeTimedSerializer(config.SECRET_KEY, salt="shopify-edicion")


@app.post("/api/pedidos/{pedido_id}/edicion")
def previsualizar_edicion(pedido_id: int, datos: EdicionLineas, u: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    if not p["shopify_id"] or not shopify.configurado():
        raise HTTPException(409, "Este pedido no está conectado a Shopify")
    lineas = {l["id"]: l for l in p["lineas"]}
    cantidades = {}
    for lid, cantidad in datos.cantidades.items():
        linea = lineas.get(lid)
        if not linea or not linea["shopify_linea"] or not 0 <= cantidad <= 100:
            raise HTTPException(422, "Selecciona productos y cantidades válidos")
        if cantidad != linea["cantidad"]:
            cantidades[linea["shopify_linea"]] = cantidad
    if not cantidades and not datos.nuevas:
        raise HTTPException(422, "Indica algún cambio antes de calcular el total")
    try:
        cambio = shopify.editar_lineas(p["shopify_id"], cantidades, [l.model_dump() for l in datos.nuevas])
    except (RuntimeError, ValueError, httpx.HTTPError) as e:
        raise HTTPException(422, str(e)) from e
    return {"total": cambio["total"], "confirmacion": firma_edicion.dumps([pedido_id, u["usuario"], cambio["edicion"]])}


class ConfirmacionEdicion(BaseModel):
    confirmacion: str = Field(max_length=1000)


@app.post("/api/pedidos/{pedido_id}/edicion/confirmar")
def confirmar_edicion(pedido_id: int, datos: ConfirmacionEdicion, u: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    try:
        pid, usuario, edicion = firma_edicion.loads(datos.confirmacion, max_age=300)
    except BadSignature as e:
        raise HTTPException(409, "La previsualización ha caducado. Vuelve a calcular el total.") from e
    if (pid, usuario) != (pedido_id, u["usuario"]):
        raise HTTPException(403, "Confirmación de edición no válida")
    try:
        shopify.confirmar_edicion(edicion)
    except (RuntimeError, ValueError, httpx.HTTPError) as e:
        raise HTTPException(422, str(e)) from e
    db.anotar(pedido_id, "Productos del pedido actualizados en Shopify", u["nombre"])
    try:
        pedido, _ = _sincronizar_datos(p)
    except Exception:
        log.exception("Shopify guardó la edición, pero falló la actualización del pedido %s en el taller", pedido_id)
        return {"pedido": p, "aviso": "Shopify guardó los cambios. Reabre la ficha para actualizar."}
    return {"pedido": pedido}


class Bulto(BaseModel):
    gramos: int = Field(ge=10, le=30000)
    largo: float = Field(ge=1, le=160)
    ancho: float = Field(ge=1, le=160)
    alto: float = Field(ge=1, le=160)


@app.post("/api/pedidos/{pedido_id}/etiqueta/tarifas")
def tarifas_etiqueta(pedido_id: int, b: Bulto, u: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    bulto = {"weight": {"value": f"{b.gramos / 1000:.3f}", "unit": "kg"},
             "dimensions": {"length": str(b.largo), "width": str(b.ancho), "height": str(b.alto), "unit": "cm"}}
    try:
        return expedicion.cotizar(p, bulto, u["usuario"])
    except (ValueError, httpx.HTTPError) as e:
        raise HTTPException(422, str(e)) from e


class ArticuloAduana(BaseModel):
    linea: int
    descripcion: str = Field(pattern=r"^.*\S.*$", max_length=255)
    codigo_sa: str = Field(pattern=r"^[0-9]{6,12}$")
    origen: str = Field(pattern=r"^[a-zA-Z]{2}$")
    peso_gramos: int = Field(ge=1, le=30000)
    valor_unitario: Decimal = Field(gt=0, max_digits=10, decimal_places=2)


class DatosAduana(BaseModel):
    factura: str = Field(pattern=r"^.*\S.*$", max_length=40)
    fecha_factura: date
    tipo_exportacion: Literal["commercial_b2c", "commercial_b2b"] = "commercial_b2c"
    nif_destinatario: str = Field(default="", max_length=100)
    tipo_id_destinatario: Literal["NID", "VAT", "PAS"] = "NID"
    nif_remitente: str = Field(default="", max_length=100)
    eori_remitente: str = Field(default="", max_length=100)
    articulos: list[ArticuloAduana] = Field(min_length=1, max_length=100)


class CompraEtiqueta(ConfirmacionEdicion):
    aduana: DatosAduana | None = None


@app.post("/api/pedidos/{pedido_id}/etiqueta")
def comprar_etiqueta(pedido_id: int, datos: CompraEtiqueta, u: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    try:
        pid, usuario, bulto, seleccion, entrega = expedicion.firma.loads(datos.confirmacion, max_age=300)
    except BadSignature as e:
        raise HTTPException(409, "La tarifa ha caducado. Consulta de nuevo el precio.") from e
    if (pid, usuario) != (pedido_id, u["usuario"]):
        raise HTTPException(403, "Confirmación de etiqueta no válida")
    if p["oculto"] or p["fase"] >= ENVIADO:
        raise HTTPException(409, "El pedido ya está enviado u oculto")
    existente = expedicion.obtener(pedido_id)
    if existente:
        return existente
    try:
        if entrega != expedicion._entrega(p):
            raise ValueError("La dirección ha cambiado. Consulta de nuevo el precio.")
        if p["shopify_id"] and shopify.configurado() and shopify.etiquetas_pedido(p["shopify_id"]):
            raise ValueError("El pedido ya tiene una etiqueta en Shopify. Imprímela desde Expedición.")
        aduana = None
        if seleccion.get("requiere_aduana"):
            if datos.aduana is None:
                raise ValueError("Completa la declaración de aduanas antes de comprar esta tarifa.")
            aduana = expedicion.preparar_aduana(p, datos.aduana.model_dump(mode="json"), bulto)
        return expedicion.crear(p, bulto, seleccion, aduana)
    except (ValueError, RuntimeError, httpx.HTTPError) as e:
        raise HTTPException(422, str(e)) from e


@app.get("/api/pedidos/{pedido_id}/etiqueta")
def imprimir_etiqueta(pedido_id: int, tipo: Literal["label", "customs-declaration"] = "label",
                       _: dict = Depends(socio)):
    e = expedicion.obtener(pedido_id)
    if not e or (tipo != "label" and not e["requiere_aduana"]):
        raise HTTPException(404, "El pedido todavía no tiene ese documento")
    try:
        pdf = expedicion.documento(e["bulto"], tipo)
    except (ValueError, httpx.HTTPError) as ex:
        raise HTTPException(502, str(ex)) from ex
    nombre = "etiqueta" if tipo == "label" else "aduana"
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'inline; filename="{nombre}-{pedido_id}.pdf"'})


@app.get("/api/pedidos/{pedido_id}/albaran", response_class=HTMLResponse)
def albaran(pedido_id: int, _: dict = Depends(socio)):
    p = _pedido_existente(pedido_id)
    d = p["direccion"]
    receptor = " ".join((p["nombre"], p["apellidos"] or "")).strip()
    direccion = [d.get("company"), d.get("address1"), d.get("address2"),
                 " ".join((d.get("zip", ""), d.get("city", p["ciudad"] or ""))).strip(),
                 d.get("provinceCode"), d.get("countryCode")]
    lineas = "".join(f"<tr><td>{escape(l['producto'])}<small>{escape(l['variante'])}</small></td>"
                     f"<td>{l['cantidad']}</td></tr>" for l in p["lineas"])
    entrega = "<br>".join(escape(x) for x in direccion if x)
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
    <title>Albarán #{pedido_id} · Casi Tú 3D</title>
    <style>body{{margin:32px auto;padding:0 20px;max-width:760px;font:16px/1.5 system-ui;color:#17212b}}
    img{{width:200px}} table{{width:100%;border-collapse:collapse;margin:2em 0}}
    th,td{{border-bottom:1px solid #bbb;text-align:left;padding:.6em}} small{{display:block}}
    button{{margin-bottom:20px;padding:8px 14px}} @media print{{button{{display:none}}}}</style>
    <main><img src="/marca/logo.png" alt="Casi Tú 3D"><h1>Albarán de entrega #{pedido_id}</h1>
    <p>Fecha del pedido {escape(p['creado'])}</p><p><strong>{escape(receptor)}</strong><br>{entrega}</p>
    <table><thead><tr><th>Producto</th><th>Cantidad</th></tr></thead><tbody>{lineas}</tbody></table>
    <button onclick="window.print()">Imprimir albarán</button></main></html>"""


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
            if shopify.guardar(pedido, lineas, origen="Pedido recibido de Shopify"):
                tareas.add_task(actualizar_pedido_nuevo, pedido["id"])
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
def actualizar_pedido_nuevo(pedido_id: int):
    p = db.obtener_pedido(pedido_id)
    if not p:
        return
    if shopify.configurado() and p["shopify_id"]:
        try:
            _sincronizar_datos(p)
        except Exception:
            log.exception("No se pudieron cargar las imágenes del pedido Shopify %s", pedido_id)
    if p["personalizado"]:
        bocetos_automaticos(pedido_id)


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
    _, l = _linea_personalizada(pedido_id, linea_id)
    m = _modelo_permitido(pc, meshy.MODELOS_IMAGEN)
    return _meshy(lambda: meshy.pedir_cambio(pedido_id, linea_id, pc.instrucciones.strip(), m, producto=l["producto"]), pedido_id,
                  f"Cambio pedido al boceto: {pc.instrucciones.strip()}", u["nombre"])


@app.post("/api/pedidos/{pedido_id}/lineas/{linea_id}/modelo3d")
def modelo3d(pedido_id: int, linea_id: int, op: OpcionesMeshy | None = None, u: dict = Depends(socio)):
    _, l = _linea_personalizada(pedido_id, linea_id)
    m = _modelo_permitido(op, meshy.MODELOS_3D)
    return _meshy(lambda: meshy.crear_modelo(pedido_id, linea_id, m), pedido_id,
                  f"Boceto aprobado: Meshy crea el modelo 3D de {l['producto']}", u["nombre"])


class Cuello(BaseModel):
    x: float = Field(gt=0, lt=1)
    altura: float = Field(gt=0.15, lt=0.9)


class CorteFigura(BaseModel):
    cuellos: list[Cuello] = Field(min_length=1, max_length=2)
    altura_mm: float = Field(ge=50, le=350)
    diametro_mm: float = Field(ge=2.5, le=14)
    holgura_mm: float = Field(ge=0.1, le=0.8)
    profundidad_mm: float = Field(ge=2, le=12)


@app.post("/api/modelos/{mid}/piezas")
def piezas_modelo(mid: int, datos: CorteFigura, _: dict = Depends(socio)):
    m = meshy.obtener(mid)
    if not m or m["estado"] != "SUCCEEDED" or m["tipo"] != "modelo" or not m["archivo"]:
        raise HTTPException(404, "Todavía no hay modelo 3D listo para este producto")
    p = _pedido_existente(m["pedido_id"])
    l = next((l for l in p["lineas"] if l["id"] == m["linea_id"]), None)
    if not l or len(datos.cuellos) != meshy.cuellos_para(l["producto"]):
        raise HTTPException(422, "Marca un cuello por cada figura del producto")
    try:
        archivo = piezas.preparar(meshy.CARPETA / m["archivo"], [(c.x, c.altura) for c in datos.cuellos],
                                   datos.altura_mm, datos.diametro_mm, datos.holgura_mm, datos.profundidad_mm)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    return Response(archivo, media_type="application/zip", headers={
        "Content-Disposition": f'attachment; filename="pedido-{p["id"]}-piezas-{mid}.zip"'})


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


@app.get("/api/conversaciones")
def bandeja(_: dict = Depends(socio)):
    return {"conversaciones": correos.conversaciones(), "zoho": zoho.configurado(), "gmail": gmail.configurado(),
            "ia": correos.ia_configurada()}


@app.get("/api/conversaciones/{cid}")
def ver_conversacion(cid: int, _: dict = Depends(socio)):
    if not correos.obtener(cid):
        raise HTTPException(404, "La conversación no existe")
    hilo = correos.detalle(cid)
    hilo["actual"] = _correo(hilo["id"])
    return hilo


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
    except ValueError as e:
        raise HTTPException(409, str(e))
    except Exception as e:
        log.exception("Fallo al preparar el borrador %s", cid)
        raise HTTPException(502, f"La IA no pudo preparar el borrador: {e}")
    return _correo(cid)


class TextoCorreo(BaseModel):
    texto: str = Field(max_length=20000)


@app.put("/api/correos/{cid}/borrador")
def guardar_borrador(cid: int, t: TextoCorreo, _: dict = Depends(socio)):
    _correo(cid)
    try:
        correos.editar_borrador(cid, t.texto)
    except ValueError as e:
        raise HTTPException(409, str(e))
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
        raise HTTPException(502, f"No se pudo enviar: {e}")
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
    try:
        correos.descartar(cid, u["nombre"])
    except ValueError as e:
        raise HTTPException(409, str(e))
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


@app.get("/panel/manifiesto.webmanifest")
def manifiesto_panel():
    return FileResponse(ESTATICOS / "panel" / "manifiesto.webmanifest", media_type="application/manifest+json")


app.mount("/marca", StaticFiles(directory=ESTATICOS / "marca"), name="marca")
@app.get("/panel/")
@app.get("/panel/{pagina}.html")
def pagina_panel(pagina: str = "index"):
    if pagina not in {"index", "tablero", "pendientes", "calendario", "correos"}:
        raise HTTPException(404)
    return FileResponse(WEB / f"{pagina}.html")


app.mount("/panel/_next", StaticFiles(directory=WEB / "_next", check_dir=False), name="next")
app.mount("/panel", StaticFiles(directory=ESTATICOS / "panel", html=True), name="panel")
