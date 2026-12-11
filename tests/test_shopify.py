import base64
import hashlib
import hmac
import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app import config, db, shopify

SECRETO = b"secreto-de-test"

# Pedido con la misma forma que los reales de la tienda (datos inventados).
PEDIDO = {
    "id": 999001, "admin_graphql_api_id": "gid://shopify/Order/999001", "name": "#1095", "order_number": 1095,
    "created_at": "2026-12-01T23:30:00Z",          # ya es 2 de diciembre en España
    "email": "cliente@ejemplo.com", "total_price": "34.99", "cancelled_at": None,
    "customer": {"first_name": "Lucía", "last_name": "Pérez", "email": "cliente@ejemplo.com"},
    "shipping_address": {"first_name": "Lucía", "last_name": "Pérez Gil", "city": "Sevilla"},
    "line_items": [
        {"title": "Funko Pop personalizado desde foto", "variant_title": "Sin caja", "quantity": 1, "price": "29.99",
         "product_id": 15721732637020, "properties": [
             {"name": "Foto principal", "value": "https://cdn.shopify.com/s/files/1/0/uploads/a.jpg"},
             {"name": "Instrucciones", "value": "Con la chaqueta negra"},
             {"name": "Color de la base", "value": "Negro"},
             {"name": "_interno", "value": "no mostrar"}]},
        {"title": "Tip", "variant_title": None, "quantity": 1, "price": "5.00", "product_id": None, "properties": []},
    ],
}


def enviar(cliente, cuerpo: dict, tema="orders/create", firma=None):
    raw = json.dumps(cuerpo).encode()
    firma = firma or base64.b64encode(hmac.new(SECRETO, raw, hashlib.sha256).digest()).decode()
    return cliente.post("/webhooks/shopify", content=raw,
                        headers={"X-Shopify-Hmac-Sha256": firma, "X-Shopify-Topic": tema,
                                 "Content-Type": "application/json"})


def test_webhook_rechaza_firma_falsa(cliente):
    assert enviar(cliente, PEDIDO, firma="falsa").status_code == 401
    assert not db.existe_pedido(1095)


def test_webhook_crea_pedido_personalizado(cliente):
    assert enviar(cliente, PEDIDO).status_code == 200
    p = db.obtener_pedido(1095)
    assert p["personalizado"] and p["fase"] == 0 and p["modelo"] == "revisar"
    assert p["creado"] == "2026-12-02"                         # fecha en hora de España
    # Sin Shopify conectado se calcula: 10 y 15 laborables saltando el 7, 8 y 25 de diciembre.
    assert (p["envio_desde"], p["envio_hasta"]) == ("2026-12-18", "2026-12-28")
    assert [l["producto"] for l in p["lineas"]] == ["Funko Pop personalizado desde foto"]   # sin la propina
    at = p["lineas"][0]["atributos"]
    assert at["Instrucciones"] == "Con la chaqueta negra" and "_interno" not in at
    assert p["apellidos"] == "Pérez Gil" and p["ciudad"] == "Sevilla"


def test_webhook_repetido_no_duplica(cliente):
    enviar(cliente, PEDIDO)
    enviar(cliente, PEDIDO)
    assert len([x for x in db.listar_pedidos() if x["id"] == 1095]) == 1


def test_pedido_de_catalogo_empieza_imprimiendo(cliente):
    catalogo = {**PEDIDO, "name": "#1096", "line_items": [
        {"title": "Quevedo – El Baifo", "variant_title": "Con caja", "quantity": 1, "price": "34.99",
         "product_id": 1, "properties": [{"name": "Caja incluida", "value": "Sí (+€9,99)"}]}]}
    enviar(cliente, catalogo)
    p = db.obtener_pedido(1096)
    assert not p["personalizado"] and p["fase"] == 1 and p["modelo"] is None


def test_cancelado_se_oculta(cliente):
    enviar(cliente, PEDIDO)
    enviar(cliente, {**PEDIDO, "cancelled_at": "2026-12-02T10:00:00Z"}, tema="orders/cancelled")
    p = db.obtener_pedido(1095)
    assert p["oculto"] and p["actividad"][0]["texto"] == "Pedido cancelado en Shopify"


def test_seguimiento_no_ensena_fotos_ni_instrucciones(cliente):
    enviar(cliente, PEDIDO)
    texto = cliente.get("/api/seguimiento/1095").text
    for privado in ("uploads", "chaqueta", "Pérez", "Sevilla", "cliente@ejemplo.com"):
        assert privado not in texto


def test_desde_graphql():
    o = {"id": "gid://shopify/Order/1", "name": "#1074", "createdAt": "2026-11-20T18:53:09Z", "email": "x@y.z",
         "customer": {"firstName": "Ester", "lastName": "E"}, "shippingAddress": {"firstName": "Ester", "lastName": "E", "city": "Leganés"},
         "totalPriceSet": {"shopMoney": {"amount": "29.99"}},
         "lineItems": {"nodes": [{"title": "LUCHO RK Y LA PANTERA", "variantTitle": "Sin caja", "quantity": 1,
                                  "originalUnitPriceSet": {"shopMoney": {"amount": "25.0"}}, "requiresShipping": True,
                                  "customAttributes": []}]}}
    pedido, lineas = shopify.desde_graphql(o)
    assert pedido["id"] == 1074 and pedido["fase"] == 1 and lineas[0]["variante"] == "Sin caja"


def test_fecha_limite_es_la_de_shopify():
    # Pedido #1074: Shopify dice "Preparar antes de" el 3 de diciembre.
    o = {"id": "gid://shopify/Order/1", "name": "#1074", "createdAt": "2026-11-20T18:53:09Z", "email": "",
         "shippingAddress": {"firstName": "Ester", "lastName": "E", "city": "Leganés"},
         "totalPriceSet": {"shopMoney": {"amount": "29.99"}},
         "lineItems": {"nodes": [{"title": "LUCHO RK Y LA PANTERA", "variantTitle": "Sin caja", "quantity": 1,
                                  "originalUnitPriceSet": {"shopMoney": {"amount": "25.0"}}, "requiresShipping": True,
                                  "customAttributes": []}]},
         "fulfillmentOrders": {"nodes": [{"fulfillBy": "2026-12-03T11:00:00Z"}]}}
    pedido, _ = shopify.desde_graphql(o)
    assert pedido["envio_hasta"] == date(2026, 12, 3)
    assert pedido["envio_desde"] <= pedido["envio_hasta"]


def test_importar_corrige_fechas_de_pedidos_guardados(cliente, monkeypatch):
    enviar(cliente, PEDIDO)                      # se guarda con la fecha calculada
    gid = db.obtener_pedido(1095)["shopify_id"]
    o = {"id": gid, "name": "#1095", "createdAt": "2026-12-01T20:27:12Z", "email": "", "cancelledAt": None,
         "shippingAddress": {}, "totalPriceSet": {"shopMoney": {"amount": "29.99"}},
         "lineItems": {"nodes": []}, "fulfillmentOrders": {"nodes": [{"fulfillBy": "2026-12-16T11:00:00Z"}]}}
    monkeypatch.setattr(shopify, "graphql", lambda *a, **k: {"orders": {
        "nodes": [o], "pageInfo": {"hasNextPage": False, "endCursor": None}}})
    assert shopify.importar_abiertos() == (0, 1, 1)
    assert db.obtener_pedido(1095)["envio_hasta"] == "2026-12-16"
    assert shopify.importar_abiertos() == (0, 1, 0)   # ya estaba bien: no se toca


# --- Estados en Shopify ----------------------------------------------------
from .conftest import entrar  # noqa: E402


class ShopifyFalso:
    """Apunta lo que la app le pide a Shopify."""
    def __init__(self, monkeypatch, falla=False):
        self.llamadas, self.falla = [], falla
        monkeypatch.setattr(shopify, "configurado", lambda: True)
        monkeypatch.setattr(shopify, "fechas_etiquetas", lambda _: {})
        monkeypatch.setattr(shopify, "reportar_fase", self._reg("en_curso"))
        monkeypatch.setattr(shopify, "marcar_preparado", self._reg("preparado", "gid://shopify/Fulfillment/1"))
        monkeypatch.setattr(shopify, "anadir_seguimiento", self._reg("seguimiento"))

    def _reg(self, nombre, devuelve=None):
        def f(*args, **kw):
            if self.falla:
                raise RuntimeError("Shopify caído")
            self.llamadas.append((nombre, args, kw))
            return devuelve
        return f

    @property
    def nombres(self):
        return [n for n, _, _ in self.llamadas]


def test_flujo_completo_de_estados(cliente, monkeypatch):
    s = ShopifyFalso(monkeypatch)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    cliente.patch("/api/pedidos/1095", json={"nota": "algo"})          # revisando el modelo: nada
    assert s.nombres == []
    cliente.patch("/api/pedidos/1095", json={"fase": 2})               # imprimiendo -> En curso
    cliente.patch("/api/pedidos/1095", json={"fase": 3})               # pintando -> sigue En curso
    assert s.nombres == ["en_curso", "en_curso"]
    p = cliente.patch("/api/pedidos/1095", json={"fase": 4}).json()
    assert p["fase"] == 4 and not p["shopify_enviado"] and not p["oculto"]
    assert s.nombres == ["en_curso", "en_curso"]
    p = cliente.patch("/api/pedidos/1095", json={"fase": 5, "seguimiento": "PQ123"}).json()
    assert s.llamadas[-1][0] == "preparado" and s.llamadas[-1][2] == {"avisar": True}
    assert p["shopify_seguimiento"] == "PQ123" and p["aviso"] == ""
    cliente.patch("/api/pedidos/1095", json={"seguimiento": "PQ123"})
    assert s.nombres == ["en_curso", "en_curso", "preparado"]


def test_enviar_directamente_prepara_y_avisa(cliente, monkeypatch):
    s = ShopifyFalso(monkeypatch)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    p = cliente.patch("/api/pedidos/1095", json={"fase": 5, "seguimiento": "PQ9"}).json()
    assert s.llamadas[-1][0] == "preparado" and s.llamadas[-1][2] == {"avisar": True}
    assert p["shopify_seguimiento"] == "PQ9"


def test_volver_a_revisar_modelo_no_toca_shopify(cliente, monkeypatch):
    s = ShopifyFalso(monkeypatch)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    cliente.patch("/api/pedidos/1095", json={"fase": 2})
    cliente.patch("/api/pedidos/1095", json={"fase": 0})
    assert s.nombres == ["en_curso"]


def test_si_shopify_falla_se_guarda_y_se_puede_reintentar(cliente, monkeypatch):
    s = ShopifyFalso(monkeypatch, falla=True)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    p = cliente.patch("/api/pedidos/1095", json={"fase": 5}).json()
    assert p["fase"] == 5 and not p["shopify_enviado"] and "caído" in p["aviso"]
    s.falla = False
    p = cliente.post("/api/pedidos/1095/shopify-sincronizar").json()
    assert p["shopify_enviado"] is True

def test_por_enviar_no_prepara_al_entrar_ni_al_reintentar(cliente, monkeypatch):
    s = ShopifyFalso(monkeypatch)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    for datos in ({"fase": 4}, {"fase": 4}, {"seguimiento": "PQ45"}):
        p = cliente.patch("/api/pedidos/1095", json=datos).json()
        assert p["fase"] == 4 and not p["shopify_enviado"] and not p["oculto"]
    assert cliente.post("/api/pedidos/1095/shopify-sincronizar").status_code == 400
    assert s.nombres == []


def test_enlace_shopify_usa_el_id_real_del_pedido_y_requiere_sesion(cliente, monkeypatch):
    monkeypatch.setattr(config, "SHOPIFY_TIENDA", "casi-tu-3d.myshopify.com")
    enviar(cliente, PEDIDO)
    ruta = "/api/pedidos/1095/abrir-shopify"
    assert cliente.get(ruta, follow_redirects=False).status_code == 401
    entrar(cliente)
    destino = cliente.get(ruta, follow_redirects=False)
    assert destino.status_code == 302
    assert destino.headers["location"] == "https://admin.shopify.com/store/casi-tu-3d/orders/999001"
    assert destino.headers["Cache-Control"] == "private, no-store"

def test_fecha_original_ignora_preparaciones_sin_etiqueta_y_etiquetas_anuladas(monkeypatch):
    def envio(estado, etiqueta, eventos):
        return {"status": estado, "shippingLabel": {"id": "test"} if etiqueta else None,
                "events": {"nodes": [{"status": tipo, "happenedAt": dia} for tipo, dia in eventos]}}

    r = {"nodes": [
        {"id": "gid://shopify/Order/999001", "fulfillments": [
            envio("SUCCESS", True, [("LABEL_PURCHASED", "2026-12-10T10:51:07Z"),
                                    ("LABEL_PRINTED", "2026-12-11T09:00:00Z")]),
            envio("CANCELLED", True, [("LABEL_PURCHASED", "2026-12-11T18:00:00Z")]),
        ]},
        {"id": "gid://shopify/Order/999002", "fulfillments": [
            envio("SUCCESS", False, [("CONFIRMED", "2026-12-09T10:00:00Z")]),
        ]},
        None,
    ]}
    monkeypatch.setattr(shopify, "graphql", lambda *_: r)
    assert shopify.fechas_etiquetas(["999001", "999002"]) == {
        "gid://shopify/Order/999001": date(2026, 12, 10)
    }


def test_marcar_como_enviado_recupera_una_etiqueta_comprada_ayer(cliente, monkeypatch):
    ShopifyFalso(monkeypatch)
    enviar(cliente, PEDIDO)
    entrar(cliente)
    gid = PEDIDO["admin_graphql_api_id"]
    ayer = datetime.now(ZoneInfo(config.ZONA_HORARIA)).date() - timedelta(days=1)
    monkeypatch.setattr(shopify, "fechas_etiquetas", lambda _: {gid: ayer})
    p = cliente.patch("/api/pedidos/1095", json={"fase": 5}).json()
    assert p["enviado_el"] == ayer.isoformat()


def test_reconciliar_fechas_corrige_pedidos_enviados_y_preserva_la_fase(cliente, monkeypatch):
    enviar(cliente, PEDIDO)
    db.actualizar_pedido(1095, {"fase": 5, "enviado_el": "2026-12-11", "oculto": True})
    gid = PEDIDO["admin_graphql_api_id"]
    monkeypatch.setattr(db, "pedidos_enviados_de_shopify", lambda _: [{"id": 1095, "shopify_id": gid}])
    monkeypatch.setattr(shopify, "fechas_etiquetas", lambda _: {gid: date(2026, 12, 10)})
    assert shopify.recuperar_fechas_envio() == 1
    assert shopify.recuperar_fechas_envio() == 0
    p = db.obtener_pedido(1095)
    assert p["enviado_el"] == "2026-12-10" and p["fase"] == 5 and p["oculto"]
