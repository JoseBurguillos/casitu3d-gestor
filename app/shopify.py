"""Conexión con Shopify: recibir pedidos nuevos (webhook) e importar los que ya están abiertos.

La app se crea en el Dev Dashboard de Shopify y se instala en la tienda. Con su ID y su clave
secreta pedimos un permiso de acceso (dura 24 h) y con la misma clave comprobamos los webhooks.

Uso desde la terminal:
    python -m app.shopify importar                       # trae los pedidos abiertos sin enviar
    python -m app.shopify webhooks https://panel.casitu3d.com/webhooks/shopify
"""
import base64
import hashlib
import hmac
import logging
import re
import sys
import time
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from . import config, db, fases, fechas

# --- Acceso a la API ------------------------------------------------------
log = logging.getLogger(__name__)
_token = {"valor": "", "caduca": 0.0}


def configurado() -> bool:
    return bool(config.SHOPIFY_TIENDA and config.SHOPIFY_CLIENT_ID and config.SHOPIFY_CLIENT_SECRET)


def _obtener_token() -> str:
    if _token["valor"] and _token["caduca"] > time.time() + 60:
        return _token["valor"]
    r = httpx.post(f"https://{config.SHOPIFY_TIENDA}/admin/oauth/access_token", timeout=20, data={
        "grant_type": "client_credentials",
        "client_id": config.SHOPIFY_CLIENT_ID,
        "client_secret": config.SHOPIFY_CLIENT_SECRET,
    })
    r.raise_for_status()
    datos = r.json()
    _token.update(valor=datos["access_token"], caduca=time.time() + int(datos.get("expires_in", 3600)))
    return _token["valor"]


def graphql(consulta: str, variables: dict | None = None) -> dict:
    r = httpx.post(f"https://{config.SHOPIFY_TIENDA}/admin/api/{config.SHOPIFY_API_VERSION}/graphql.json",
                   headers={"X-Shopify-Access-Token": _obtener_token()},
                   json={"query": consulta, "variables": variables or {}}, timeout=30)
    r.raise_for_status()
    datos = r.json()
    if datos.get("errors"):
        raise RuntimeError(f"Shopify devolvió un error: {datos['errors'][0].get('message', datos['errors'][0])}")
    return datos["data"]


# --- Webhooks -------------------------------------------------------------
def firma_valida(cuerpo: bytes, firma: str | None) -> bool:
    """Shopify firma cada webhook con la clave secreta de la app (HMAC-SHA256 en base64)."""
    if not firma or not config.SHOPIFY_CLIENT_SECRET:
        return False
    calc = base64.b64encode(hmac.new(config.SHOPIFY_CLIENT_SECRET.encode(), cuerpo, hashlib.sha256).digest())
    return hmac.compare_digest(calc.decode(), firma)


# --- Traducir un pedido de Shopify a nuestro formato -----------------------
def numero_pedido(nombre: str) -> int:
    """'#1094' -> 1094"""
    digitos = re.sub(r"\D", "", nombre or "")
    if not digitos:
        raise ValueError(f"Número de pedido no válido: {nombre!r}")
    return int(digitos)


def _fecha_local(marca: str) -> date:
    return datetime.fromisoformat(marca.replace("Z", "+00:00")).astimezone(ZoneInfo(config.ZONA_HORARIA)).date()


es_personalizada = db.es_personalizada


def _preparar_antes(nodos: list[dict] | None) -> date | None:
    """La fecha "Preparar antes de" que enseña Shopify (la más temprana si hay varias)."""
    dias = [_fecha_local(n["fulfillBy"]) for n in nodos or [] if n.get("fulfillBy")]
    return min(dias) if dias else None


def aplicar_fecha_shopify(pedido: dict, preparar_antes: date | None):
    """La fecha límite es la de Shopify; la primera fecha nunca puede quedar después de ella."""
    if preparar_antes:
        pedido["envio_hasta"] = preparar_antes
        pedido["envio_desde"] = min(pedido["envio_desde"], preparar_antes)


def consultar_preparar_antes(shopify_id: str) -> date | None:
    """Pregunta a Shopify la fecha "Preparar antes de". None si no se puede saber."""
    if not configurado() or not shopify_id:
        return None
    try:
        d = graphql("""query($id: ID!) { order(id: $id) { fulfillmentOrders(first: 10) { nodes { fulfillBy } } } }""",
                    {"id": shopify_id})
        return _preparar_antes((d.get("order") or {}).get("fulfillmentOrders", {}).get("nodes"))
    except Exception:
        return None


def construir_pedido(*, numero: int, shopify_id: str, creado: date, nombre: str, apellidos: str,
                     email: str, ciudad: str, total: float, lineas: list[dict],
                     preparar_antes: date | None = None) -> tuple[dict, list[dict]]:
    # Las líneas sin producto (propinas, ajustes) no se fabrican.
    lineas = [l for l in lineas if l.pop("es_producto", True)]
    personalizado = any(es_personalizada(l["producto"], l["atributos"]) for l in lineas)
    a = db.ajustes()
    desde, hasta = fechas.rango_envio(creado, int(a["plazo_min"]), int(a["plazo_max"]))
    pedido = {
        "id": numero, "shopify_id": shopify_id, "nombre": nombre or "Cliente", "apellidos": apellidos or "",
        "email": email or "", "ciudad": ciudad or "", "creado": creado, "personalizado": int(personalizado),
        "fase": fases.REVISAR if personalizado else fases.POR_IMPRIMIR, "modelo": "revisar" if personalizado else None,
        "envio_desde": desde, "envio_hasta": hasta, "total": total, "nota": "",
    }
    aplicar_fecha_shopify(pedido, preparar_antes)
    return pedido, lineas


DIRECCION_CAMPOS = ("firstName", "lastName", "company", "address1", "address2", "city",
                    "zip", "provinceCode", "countryCode", "phone")
DIRECCION_GQL = "firstName lastName company address1 address2 city zip provinceCode countryCodeV2 phone"
LINEAS_GQL = """id title variantTitle quantity currentQuantity requiresShipping
    image { url(transform: {maxWidth: 240}) }
    originalUnitPriceSet { shopMoney { amount } } customAttributes { key value }"""


def _direccion(d):
    return {k: d.get(k) or "" for k in DIRECCION_CAMPOS if d.get(k)} | (
        {"countryCode": d["countryCodeV2"]} if d.get("countryCodeV2") else {})


def _linea(o):
    return {"producto": o["title"], "variante": o.get("variantTitle") or "",
            "cantidad": o.get("currentQuantity", o["quantity"]),
            "precio": float(o["originalUnitPriceSet"]["shopMoney"]["amount"]),
            "atributos": {a["key"]: a["value"] for a in o.get("customAttributes") or [] if not a["key"].startswith("_")},
            "es_producto": o.get("requiresShipping", True),
            "shopify_linea": o.get("id", ""), "imagen": (o.get("image") or {}).get("url", "")}


def desde_webhook(o: dict) -> tuple[dict, list[dict]]:
    """Pedido tal como llega en el webhook orders/create (formato REST)."""
    dir_ = o.get("shipping_address") or {}
    cli = o.get("customer") or {}
    lineas = [{
        "producto": li.get("title", ""), "variante": li.get("variant_title") or "",
        "cantidad": int(li.get("quantity", 1)), "precio": float(li.get("price") or 0),
        "atributos": {p["name"]: p["value"] for p in li.get("properties") or []
                      if p.get("name") and not str(p["name"]).startswith("_")},
        "es_producto": li.get("product_id") is not None,
        "shopify_linea": li.get("admin_graphql_api_id") or (f"gid://shopify/LineItem/{li['id']}" if li.get("id") else ""),
    } for li in o.get("line_items", [])]
    pedido, lineas = construir_pedido(
        numero=numero_pedido(o.get("name") or str(o.get("order_number", ""))),
        shopify_id=o.get("admin_graphql_api_id") or str(o.get("id")),
        creado=_fecha_local(o["created_at"]),
        nombre=dir_.get("first_name") or cli.get("first_name") or "",
        apellidos=dir_.get("last_name") or cli.get("last_name") or "",
        email=o.get("email") or cli.get("email") or "", ciudad=dir_.get("city") or "",
        total=float(o.get("total_price") or 0), lineas=lineas)
    pedido["direccion"] = _direccion({**dir_, "firstName": dir_.get("first_name"), "lastName": dir_.get("last_name"),
                                   "provinceCode": dir_.get("province_code"), "countryCode": dir_.get("country_code")})
    return pedido, lineas


def desde_graphql(o: dict) -> tuple[dict, list[dict]]:
    """Pedido tal como lo devuelve la API GraphQL (al importar)."""
    dir_ = o.get("shippingAddress") or {}
    lineas = [_linea(li) for li in o["lineItems"]["nodes"]]
    pedido, lineas = construir_pedido(
        numero=numero_pedido(o["name"]), shopify_id=o["id"], creado=_fecha_local(o["createdAt"]),
        nombre=dir_.get("firstName") or "",
        apellidos=dir_.get("lastName") or "",
        email=o.get("email") or "", ciudad=dir_.get("city") or "",
        total=float(o["totalPriceSet"]["shopMoney"]["amount"]), lineas=lineas,
        preparar_antes=_preparar_antes((o.get("fulfillmentOrders") or {}).get("nodes")))
    pedido["direccion"] = _direccion(dir_)
    return pedido, lineas


def guardar(pedido: dict, lineas: list[dict], origen: str) -> bool:
    """Guarda el pedido si no existía (Shopify puede mandar el mismo webhook más de una vez)."""
    if db.existe_pedido(pedido["id"]):
        return False
    db.crear_pedido(pedido, lineas)
    db.anotar(pedido["id"], origen, "Shopify")
    return True


def marcar_cancelado(o: dict):
    numero = numero_pedido(o.get("name") or str(o.get("order_number", "")))
    if db.existe_pedido(numero):
        db.actualizar_pedido(numero, {"oculto": True})
        db.anotar(numero, "Pedido cancelado en Shopify", "Shopify")


# --- Importar pedidos abiertos --------------------------------------------
CONSULTA_PEDIDOS = """
query($cursor: String) {
  orders(first: 50, after: $cursor, sortKey: CREATED_AT, query: "status:open fulfillment_status:unfulfilled") {
    pageInfo { hasNextPage endCursor }
    nodes {
      id name createdAt cancelledAt email
      shippingAddress { DIRECCION_CAMPOS }
      totalPriceSet { shopMoney { amount } }
      lineItems(first: 50) { nodes { LINEAS_CAMPOS } }
      fulfillmentOrders(first: 10) { nodes { fulfillBy } }
    }
  }
}""".replace("DIRECCION_CAMPOS", DIRECCION_GQL).replace("LINEAS_CAMPOS", LINEAS_GQL)


def importar_abiertos() -> tuple[int, int, int]:
    """Trae los pedidos abiertos nuevos y pone a los ya guardados la fecha límite de Shopify.

    Devuelve (nuevos, abiertos vistos, fechas actualizadas).
    """
    nuevos = vistos = actualizados = 0
    cursor = None
    while True:
        datos = graphql(CONSULTA_PEDIDOS, {"cursor": cursor})["orders"]
        for o in datos["nodes"]:
            if o.get("cancelledAt"):
                continue
            vistos += 1
            pedido, lineas = desde_graphql(o)
            if guardar(pedido, lineas, origen="Importado desde Shopify"):
                nuevos += 1
            else:
                db.sincronizar_lineas(pedido["id"], lineas)
                if pedido["direccion"]:
                    db.actualizar_pedido(pedido["id"], {"direccion": pedido["direccion"]})
                if (_preparar_antes((o.get("fulfillmentOrders") or {}).get("nodes")) and
                        db.cambiar_fechas(pedido["id"], pedido["envio_desde"], pedido["envio_hasta"])):
                    db.anotar(pedido["id"], f"Fecha límite puesta como en Shopify: {pedido['envio_hasta']:%d/%m}", "Shopify")
                    actualizados += 1
        if not datos["pageInfo"]["hasNextPage"]:
            return nuevos, vistos, actualizados
        cursor = datos["pageInfo"]["endCursor"]


NOTAS_FASE = {fases.IMPRIMIENDO: "Imprimiendo", fases.PINTANDO: "Pintando"}


def _pendientes(shopify_id: str) -> list[str]:
    d = graphql("""query($id: ID!) { order(id: $id) { fulfillmentOrders(first: 10) { nodes { id status } } } }""",
                {"id": shopify_id})
    return [f["id"] for f in d["order"]["fulfillmentOrders"]["nodes"] if f["status"] in ("OPEN", "IN_PROGRESS")]


def id_pedido(shopify_id: str) -> str:
    return f"gid://shopify/Order/{shopify_id}" if shopify_id.isdigit() else shopify_id


def leer_pedido(shopify_id: str):
    consulta = """
      query($id: ID!, $cursor: String) {
        order(id: $id) {
          id email cancelledAt displayFinancialStatus displayFulfillmentStatus
          shippingAddress { DIRECCION_CAMPOS }
          currentTotalPriceSet { shopMoney { amount currencyCode } }
          lineItems(first: 100, after: $cursor) {
            nodes { LINEAS_CAMPOS }
            pageInfo { endCursor hasNextPage }
          }
        }
      }""".replace("DIRECCION_CAMPOS", DIRECCION_GQL).replace("LINEAS_CAMPOS", LINEAS_GQL)
    cursor = None
    lineas = []
    while True:
        orden = graphql(consulta, {"id": id_pedido(shopify_id), "cursor": cursor})["order"]
        if not orden:
            raise ValueError("Shopify no devolvió el pedido")
        pagina = orden.pop("lineItems")
        lineas.extend(l for li in pagina["nodes"] if (l := _linea(li))["es_producto"])
        if not pagina["pageInfo"]["hasNextPage"]:
            return orden, lineas
        cursor = pagina["pageInfo"]["endCursor"]


def url_admin_pedido(shopify_id: str) -> str:
    tienda = config.SHOPIFY_TIENDA.lower()
    gid = id_pedido(shopify_id)
    if not re.fullmatch(r"[a-z0-9-]+[.]myshopify[.]com", tienda):
        return ""
    if not re.fullmatch(r"gid://shopify/Order/[0-9]+", gid):
        return ""
    return f"https://admin.shopify.com/store/{tienda.split('.')[0]}/orders/{gid.rsplit('/', 1)[-1]}"


def etiquetas_pedido(shopify_id: str) -> list[dict]:
    r = graphql("""query($id: ID!) { order(id: $id) {
      fulfillments(first: 30) { status shippingLabel {
        trackingInfo { company number }
        shippingDocuments { documentType url }
      } }
    } }""", {"id": id_pedido(shopify_id)})
    orden = r.get("order")
    if orden is None:
        raise ValueError("Shopify no devolvió el pedido")
    documentos = []
    for preparacion in orden["fulfillments"]:
        etiqueta = preparacion.get("shippingLabel")
        if not etiqueta or preparacion["status"] in ("CANCELLED", "ERROR", "FAILURE"):
            continue
        tracking = etiqueta.get("trackingInfo") or {}
        for documento in etiqueta.get("shippingDocuments") or []:
            url = documento.get("url") or ""
            partes = urlsplit(url)
            if documento["documentType"] == "LABEL" and partes.scheme == "https" and partes.netloc and not partes.username:
                documentos.append({"url": url, "empresa": tracking.get("company") or "",
                                   "numero": tracking.get("number") or ""})
    return documentos


def fechas_etiquetas(pedidos: list[str]) -> dict[str, date]:
    """Recupera compras de etiquetas activas. Una preparación manual puede no tener envío."""
    r = graphql("""query($ids: [ID!]!) { nodes(ids: $ids) { ... on Order {
      id
      fulfillments(first: 10) {
        status shippingLabel { id }
        events(first: 20) { nodes { status happenedAt } }
      }
    } } }""", {"ids": [id_pedido(id_) for id_ in pedidos]})
    recuperadas = {}
    for pedido in r["nodes"]:
        if not pedido:
            continue
        fechas_bultos = []
        for envio in pedido["fulfillments"]:
            if envio["status"] != "SUCCESS" or not envio["shippingLabel"]:
                continue
            compras = [_fecha_local(e["happenedAt"]) for e in envio["events"]["nodes"]
                       if e["status"] == "LABEL_PURCHASED" and e.get("happenedAt")]
            if compras:
                fechas_bultos.append(min(compras))
        if fechas_bultos:
            recuperadas[pedido["id"]] = max(fechas_bultos)  # fecha del último bulto del pedido
    return recuperadas


def recuperar_fechas_envio() -> int:
    # La instalación puede leer los pedidos creados en los últimos 60 días.
    desde = datetime.now(ZoneInfo(config.ZONA_HORARIA)).date() - timedelta(days=59)
    pedidos = db.pedidos_enviados_de_shopify(desde)
    cambios = 0
    for inicio in range(0, len(pedidos), 20):
        lote = pedidos[inicio:inicio + 20]
        try:
            fechas = fechas_etiquetas([p["shopify_id"] for p in lote])
        except (RuntimeError, ValueError, httpx.HTTPError):
            log.exception("No se pudieron consultar las fechas de envío de un lote de Shopify")
            continue
        for p in lote:
            marca = fechas.get(id_pedido(p["shopify_id"]))
            if marca and db.guardar_fecha_original_envio(p["id"], marca):
                cambios += 1
    return cambios


def permisos() -> set[str]:
    d = graphql("{ currentAppInstallation { accessScopes { handle } } }")
    return {s["handle"] for s in d["currentAppInstallation"]["accessScopes"]}


def actualizar_datos(shopify_id: str, email: str, direccion: dict):
    r = graphql("""mutation($input: OrderInput!) { orderUpdate(input: $input) {
        order { id } userErrors { message } } }""",
        {"input": {"id": id_pedido(shopify_id), "email": email, "shippingAddress": direccion}})
    _errores(r["orderUpdate"])


def buscar_variantes(texto: str) -> list[dict]:
    r = graphql("""query($q: String!) { productVariants(first: 15, query: $q) {
        nodes { id displayName sku price image { url(transform: {maxWidth: 160}) } } } }""",
        {"q": texto})
    return r["productVariants"]["nodes"]


def editar_lineas(shopify_id: str, cantidades: dict[str, int], nuevas: list[dict]) -> dict:
    inicio = graphql("""mutation($id: ID!) { orderEditBegin(id: $id) {
        calculatedOrder { id lineItems(first: 250) { nodes { id } } } userErrors { message } } }""",
        {"id": id_pedido(shopify_id)})["orderEditBegin"]
    _errores(inicio)
    calculado = inicio["calculatedOrder"]
    edicion = calculado["id"]
    ids = {l["id"].rsplit("/", 1)[-1]: l["id"] for l in calculado["lineItems"]["nodes"]}
    for gid, cantidad in cantidades.items():
        calc = ids.get(gid.rsplit("/", 1)[-1])
        if not calc:
            raise ValueError("Shopify no permite editar uno de los productos seleccionados.")
        r = graphql("""mutation($id: ID!, $linea: ID!, $cantidad: Int!) {
          orderEditSetQuantity(id: $id, lineItemId: $linea, quantity: $cantidad) {
            userErrors { message } } }""", {"id": edicion, "linea": calc, "cantidad": cantidad})
        _errores(r["orderEditSetQuantity"])
    for nueva in nuevas:
        r = graphql("""mutation($id: ID!, $variante: ID!, $cantidad: Int!, $duplicar: Boolean!) {
          orderEditAddVariant(id: $id, variantId: $variante, quantity: $cantidad, allowDuplicates: $duplicar) {
            userErrors { message } } }""", {"id": edicion, "variante": nueva["variante"],
                                            "cantidad": nueva["cantidad"], "duplicar": True})
        _errores(r["orderEditAddVariant"])
    total = graphql("""query($id: ID!) { node(id: $id) { ... on CalculatedOrder {
      totalPriceSet { shopMoney { amount currencyCode } }
    } } }""", {"id": edicion})["node"]["totalPriceSet"]["shopMoney"]
    return {"edicion": edicion, "total": total}


def confirmar_edicion(edicion: str):
    r = graphql("""mutation($id: ID!) { orderEditCommit(id: $id, notifyCustomer: false) {
        order { id } userErrors { message } } }""", {"id": edicion})
    _errores(r["orderEditCommit"])


def reportar_fase(shopify_id: str, fase: int):
    """Deja el pedido 'En curso' en Shopify con la fase como nota (Shopify no tiene nuestras fases)."""
    for fo in _pendientes(shopify_id):
        r = graphql("""mutation($id: ID!, $p: FulfillmentOrderReportProgressInput) {
                         fulfillmentOrderReportProgress(id: $id, progressReport: $p) { userErrors { message } } }""",
                    {"id": fo, "p": {"reasonNotes": NOTAS_FASE[fase]}})["fulfillmentOrderReportProgress"]
        if r["userErrors"]:
            raise RuntimeError("; ".join(e["message"] for e in r["userErrors"]))


def _errores(r: dict):
    if r["userErrors"]:
        raise RuntimeError("; ".join(e["message"] for e in r["userErrors"]))


def marcar_preparado(shopify_id: str, numero_seguimiento: str = "", transportista: str = "",
                     avisar: bool = False) -> str:
    """Pone el pedido como 'Preparado' en Shopify. Devuelve el id de la preparación (fulfillment).

    avisar=True hace que Shopify mande al cliente el correo de envío (solo si ya hay nº de seguimiento).
    """
    pendientes = _pendientes(shopify_id)
    if not pendientes:   # ya estaba preparado (por ejemplo, a mano en Shopify): usamos esa preparación
        d = graphql("""query($id: ID!) { order(id: $id) { fulfillments(first: 10) { id } } }""", {"id": shopify_id})
        hechas = d["order"]["fulfillments"]
        return hechas[-1]["id"] if hechas else ""
    entrada = {"lineItemsByFulfillmentOrder": [{"fulfillmentOrderId": i} for i in pendientes],
               "notifyCustomer": avisar}
    if numero_seguimiento:
        entrada["trackingInfo"] = {"number": numero_seguimiento, "company": transportista or None}
    r = graphql("""mutation($f: FulfillmentInput!) { fulfillmentCreate(fulfillment: $f) {
                     fulfillment { id } userErrors { field message } } }""", {"f": entrada})["fulfillmentCreate"]
    _errores(r)
    return r["fulfillment"]["id"]


def anadir_seguimiento(fulfillment_id: str, numero: str, transportista: str = ""):
    """Añade el nº de seguimiento a un pedido ya preparado. Shopify avisa al cliente por correo."""
    r = graphql("""mutation($id: ID!, $t: FulfillmentTrackingInput!) {
                     fulfillmentTrackingInfoUpdate(fulfillmentId: $id, trackingInfoInput: $t, notifyCustomer: true) {
                       userErrors { field message } } }""",
                {"id": fulfillment_id, "t": {"number": numero, "company": transportista or None}})
    _errores(r["fulfillmentTrackingInfoUpdate"])


def registrar_webhooks(url: str) -> list[str]:
    resultado = []
    for tema in ("ORDERS_CREATE", "ORDERS_CANCELLED"):
        d = graphql("""mutation($tema: WebhookSubscriptionTopic!, $sub: WebhookSubscriptionInput!) {
            webhookSubscriptionCreate(topic: $tema, webhookSubscription: $sub) {
              webhookSubscription { id } userErrors { field message } } }""",
                    {"tema": tema, "sub": {"uri": url, "format": "JSON"}})["webhookSubscriptionCreate"]
        resultado.append(f"{tema}: " + ("; ".join(e["message"] for e in d["userErrors"]) or "registrado"))
    return resultado


def main():
    if not configurado():
        sys.exit("Faltan SHOPIFY_TIENDA, SHOPIFY_CLIENT_ID y SHOPIFY_CLIENT_SECRET.")
    db.iniciar()
    orden = sys.argv[1] if len(sys.argv) > 1 else ""
    if orden == "importar":
        nuevos, vistos, actualizados = importar_abiertos()
        print(f"Pedidos abiertos en Shopify: {vistos}. Nuevos guardados: {nuevos}. "
              f"Fechas actualizadas: {actualizados}.")
    elif orden == "webhooks" and len(sys.argv) > 2:
        print("\n".join(registrar_webhooks(sys.argv[2])))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
