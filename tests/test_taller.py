from datetime import date
from io import BytesIO
from zipfile import ZipFile

import httpx
import numpy as np
import pytest
import trimesh
from manifold3d import Manifold

from app import avisos, config, correos, db, expedicion, meshy, piezas, shopify

from .conftest import entrar


def _figura(x=0):
    base = Manifold.cylinder(30, 18, quality=48).translate((x, 0, 0))
    cuello = Manifold.cylinder(25, 9, quality=48).translate((x, 0, 28))
    cabeza = Manifold.cylinder(32, 21, quality=48).translate((x, 0, 49))
    return base + cuello + cabeza


def _guardar_glb(solido, ruta):
    m = solido.to_mesh64()
    xyz = m.vert_properties[:, :3].copy()
    y_up = xyz[:, [0, 2, 1]]
    y_up[:, 2] *= -1
    trimesh.Trimesh(y_up, m.tri_verts, process=False).export(ruta)


@pytest.mark.parametrize("pareja", [False, True])
def test_exporta_piezas_con_encaje_sin_colisiones(tmp_path, pareja):
    ruta = tmp_path / "figura.glb"
    if pareja:
        pareja_base = Manifold.cube((140, 50, 5)).translate((-40, -25, -2))
        _guardar_glb(_figura() + _figura(60) + pareja_base, ruta)
        cortes, altura = [(40/140, 42/83), (100/140, 42/83)], 83
    else:
        _guardar_glb(_figura(), ruta)
        cortes, altura = [(0.5, 40/81)], 81
    z = piezas.preparar(ruta, cortes, altura, 6, 0.25, 5)
    with ZipFile(BytesIO(z)) as archivo:
        nombres = archivo.namelist()
        assert nombres == (["cabeza-1.stl", "cabeza-2.stl"] if pareja else ["cabeza-1.stl"]) + ["cuerpo-1.stl", "medidas.txt"]
        cuerpo = trimesh.load(BytesIO(archivo.read("cuerpo-1.stl")), file_type="stl")
        assert cuerpo.is_volume and np.isclose(cuerpo.bounds[1][2], 47 if pareja else 45)
        for nombre in [n for n in nombres if n.startswith("cabeza")]:
            cabeza = trimesh.load(BytesIO(archivo.read(nombre)), file_type="stl")
            assert cabeza.is_volume
            assert np.isclose(cabeza.bounds[0][2], 42 if pareja else 40)
            assert (47 if pareja else 45) > cabeza.bounds[0][2]


def test_rechaza_encaje_que_no_cabe(tmp_path):
    ruta = tmp_path / "figura.glb"
    _guardar_glb(_figura(), ruta)
    with pytest.raises(ValueError, match="estrecho"):
        piezas.preparar(ruta, [(0.5, 0.48)], 50, 14, 0.5, 5)


def test_pareja_pide_dos_cuellos_y_separacion():
    assert "exactly TWO" in meshy.prompt_boceto("Funko pareja personalizada", {}, 2)
    assert "clean visible gap" in meshy.prompt_boceto("Funko pareja personalizada", {}, 2)
    assert "exactly ONE" in meshy.prompt_boceto("Funko individual personalizado", {}, 1)


def _pedido(id=510, limite=date(2026, 10, 4)):
    db.crear_pedido({"id": id, "nombre": "<Ejemplo>", "apellidos": "Cliente", "creado": date(2026, 10, 1),
                     "envio_desde": date(2026, 10, 2), "envio_hasta": limite, "personalizado": False,
                     "fase": 1, "total": 40, "nota": "Interna"},
                    [{"producto":"Figura catálogo", "imagen":"https://cdn.shopify.com/ejemplo.png",
                      "shopify_linea":"gid://shopify/LineItem/30"}])
    return db.obtener_pedido(id)


def test_fase_de_producto_plazo_manual_y_albaran(cliente):
    p = _pedido()
    assert cliente.get("/api/pedidos/510/albaran").status_code == 401
    entrar(cliente)
    r = cliente.put(f"/api/pedidos/510/lineas/{p['lineas'][0]['id']}/estado", json={"fase": 3})
    assert r.json()["lineas"][0]["fase_producto"] == 3 and r.json()["fase"] == 1
    r = cliente.patch("/api/pedidos/510", json={"envio_hasta": "2026-10-25"})
    assert r.json()["envio_hasta"] == "2026-10-25"
    assert not db.cambiar_fechas(510, date(2026,10,5), date(2026,10,10))
    albaran = cliente.get("/api/pedidos/510/albaran")
    assert "&lt;Ejemplo&gt;" in albaran.text and "Figura catálogo" in albaran.text
    assert "Interna" not in albaran.text
    assert albaran.headers["Cache-Control"] == "private, no-store"


def test_rellena_foto_y_id_sin_recrear_linea(cliente):
    p = _pedido()
    viejo = p["lineas"][0]
    db.sincronizar_lineas(510, [{"producto": viejo["producto"], "variante": "", "cantidad": 4,
                               "shopify_linea": viejo["shopify_linea"], "precio": 29,
                               "atributos": {}, "imagen": "https://cdn.shopify.com/nueva.png"}], completa=True)
    nuevo = db.obtener_pedido(510)["lineas"][0]
    assert nuevo["id"] == viejo["id"]
    assert nuevo["cantidad"] == 4 and nuevo["imagen"].endswith("nueva.png")


def test_suscripcion_avisos_persistente_deduplicada(cliente, monkeypatch):
    _pedido()
    assert cliente.get("/api/avisos/clave").status_code == 401
    entrar(cliente)
    clave = cliente.get("/api/avisos/clave").json()["clave"]
    avisos.iniciar()
    assert len(clave) == 87 and avisos.publica == clave
    datos = {"endpoint": "https://fcm.googleapis.com/fcm/send/testing",
             "keys": {"auth":"A"*22, "p256dh":"B"*87}}
    assert cliente.put("/api/avisos/dispositivo", json={**datos,"endpoint":"https://example.net"}).status_code == 422
    estado = {"endpoint": datos["endpoint"]}
    assert cliente.post("/api/avisos/estado", json=estado).json() == {"activo": False}
    assert cliente.put("/api/avisos/dispositivo", json=datos).status_code == 200
    assert cliente.post("/api/avisos/estado", json=estado).json() == {"activo": True}
    correos.guardar({"origen":"zoho","externo_id":"123","carpeta_id":"15","de":"ejemplo@example.org",
                    "de_nombre":"Ejemplo","para":"ayuda@casitu3d.com","asunto":"Consulta privada",
                    "fecha":"2026-12-10","cuerpo":"privado","historial":"","pedido_id":510})
    entregas = []
    monkeypatch.setattr(avisos, "enviar", lambda _, titulo, cuerpo, url, evento: entregas.append((titulo,cuerpo,url,evento)))
    avisos.revisar()
    avisos.revisar()
    assert len(entregas) == 2
    assert any("correo" in titulo for titulo, *_ in entregas)
    assert not any("privad" in cuerpo or "<Ejemplo>" in cuerpo for _, cuerpo, *_ in entregas)


def test_no_compra_etiqueta_sin_una_tarifa_firmada(cliente):
    _pedido()
    entrar(cliente)
    r = cliente.post("/api/pedidos/510/etiqueta", json={"confirmacion":"sin-firma"})
    assert r.status_code == 409


def test_shopify_prepara_cantidades_y_confirma_en_otra_peticion(cliente, monkeypatch):
    p = _pedido()
    with db.conectar() as con:
        con.execute("UPDATE pedidos SET shopify_id='gid://shopify/Order/510' WHERE id=510")
    entrar(cliente)
    monkeypatch.setattr(shopify, "configurado", lambda: True)
    llamadas = []

    def graphql(query, v=None):
        llamadas.append(query)
        if "orderEditBegin" in query:
            return {"orderEditBegin": {"userErrors":[], "calculatedOrder": {"id":"gid://shopify/CalculatedOrder/2",
                    "lineItems":{"nodes":[{"id":"gid://shopify/CalculatedLineItem/30"}]}}}}
        if "orderEditSetQuantity" in query:
            assert v["cantidad"] == 2 and v["linea"] == "gid://shopify/CalculatedLineItem/30"
            return {"orderEditSetQuantity":{"userErrors":[]}}
        if "node(id" in query:
            return {"node":{"totalPriceSet":{"shopMoney":{"amount":"80.00","currencyCode":"EUR"}}}}
        if "orderEditCommit" in query:
            return {"orderEditCommit":{"userErrors":[]}}
        raise AssertionError(query)

    monkeypatch.setattr(shopify, "graphql", graphql)
    o = {"shippingAddress":{}, "email":"", "currentTotalPriceSet":{"shopMoney":{"amount":"80"}},
         "cancelledAt": None}
    l = {**p["lineas"][0], "cantidad":2}
    monkeypatch.setattr(shopify, "leer_pedido", lambda _: (o, [l]))
    r = cliente.post("/api/pedidos/510/edicion", json={"cantidades":{str(l["id"]):2}})
    assert r.status_code == 200 and r.json()["total"]["amount"] == "80.00"
    assert not any("orderEditCommit" in x for x in llamadas)
    r = cliente.post("/api/pedidos/510/edicion/confirmar", json={"confirmacion":r.json()["confirmacion"]})
    assert r.status_code == 200 and r.json()["pedido"]["lineas"][0]["cantidad"] == 2
    assert any("orderEditCommit" in x for x in llamadas)


def test_etiqueta_requiere_confirmacion_y_una_sola_compra(cliente, monkeypatch):
    _pedido()
    direccion = {"firstName":"Ejemplo","address1":"Calle 1","city":"Madrid","zip":"28001","countryCode":"ES"}
    db.actualizar_pedido(510, {"direccion":direccion})
    monkeypatch.setattr(config, "SENDCLOUD_PUBLIC_KEY", "publica")
    monkeypatch.setattr(config, "SENDCLOUD_SECRET_KEY", "privada")
    monkeypatch.setattr(config,"SENDCLOUD_REMITENTE", '{"name":"Casi Tú 3D","address_line_1":"Calle 2",'
                        '"city":"Madrid","postal_code":"28001","country_code":"ES"}')
    metodos = []

    def peticion(metodo, ruta, **kw):
        metodos.append(ruta)
        if ruta == "/shipping-options":
            c = {"price":{"total":{"value":"6.99","currency":"EUR"}}}
            return httpx.Response(200,json={"data":[{"code":"carrier:standard","name":"Estándar","quotes":[c]}]})
        assert kw["json"]["external_reference_id"] == "casitu3d-taller-510"
        return httpx.Response(201,json={"data":{"parcels":[{"id":42,"tracking_number":"PRUEBA123"}]}})

    monkeypatch.setattr(expedicion, "_api", peticion)
    entrar(cliente)
    r = cliente.post("/api/pedidos/510/etiqueta/tarifas",json={"gramos":500,"largo":20,"ancho":10,"alto":10})
    assert r.status_code == 200 and metodos == ["/shipping-options"]
    confirmacion = r.json()[0]["confirmacion"]
    for _ in range(2):
        r = cliente.post("/api/pedidos/510/etiqueta",json={"confirmacion":confirmacion})
        assert r.status_code == 200 and r.json()["seguimiento"] == "PRUEBA123"
    assert metodos == ["/shipping-options","/shipments/announce"]


@pytest.mark.parametrize(("pais", "codigo", "alternativa"), [
    ("ES", "28013", False),
    ("ES", "35001", True),
    ("ES", "38001", True),
    ("ES", "07001", True),
    ("ES", "51001", True),
    ("ES", "52001", True),
    ("PT", "1000-001", True),
    ("", "", False),
])
def test_preferencia_envio_por_destino(pais, codigo, alternativa):
    assert expedicion.fuera_de_la_peninsula({"countryCode": pais, "zip": codigo}) is alternativa


def test_etiqueta_shopify_descarta_documentos_no_imprimibles(cliente, monkeypatch):
    _pedido()
    with db.conectar() as con:
        con.execute("UPDATE pedidos SET shopify_id='gid://shopify/Order/510' WHERE id=510")
    db.actualizar_pedido(510, {"direccion":{"countryCode":"ES","zip":"28013"}})
    monkeypatch.setattr(config, "SHOPIFY_TIENDA", "casi-tu-3d.myshopify.com")
    monkeypatch.setattr(shopify, "configurado", lambda: True)
    documento = {"documentType":"LABEL","url":"https://shopify-shipify.s3.us-east-1.amazonaws.com/test.pdf"}
    etiqueta = {"trackingInfo":{"company":"correos","number":"001"},
                "shippingDocuments":[documento, {"documentType":"LABEL","url":"http://example.test/"},
                                     {"documentType":"OTHER","url":"https://example.test/"}]}
    monkeypatch.setattr(shopify, "graphql", lambda *_: {"order":{"fulfillments":[
        {"status":"SUCCESS","shippingLabel":etiqueta}, {"status":"CANCELLED","shippingLabel":etiqueta}
    ]}})
    assert cliente.get("/api/pedidos/510/etiquetas-shopify").status_code == 401
    entrar(cliente)
    datos = cliente.get("/api/pedidos/510/etiquetas-shopify").json()
    assert datos == {
        "pedido_url":"https://admin.shopify.com/store/casi-tu-3d/orders/510",
        "sendcloud_preferente":False,
        "etiquetas":[{"url":documento["url"],"empresa":"correos","numero":"001"}],
        "aviso":"",
    }


def test_etiqueta_canarias_solicita_aduana_y_descarta_sobre_sin_franquear(cliente, monkeypatch):
    p = _pedido()
    db.actualizar_pedido(510, {"direccion":{"countryCode":"ES", "zip":"35001", "city":"Las Palmas",
                                            "address1":"Dirección de prueba"}})
    monkeypatch.setattr(config, "SENDCLOUD_PUBLIC_KEY", "publica")
    monkeypatch.setattr(config, "SENDCLOUD_SECRET_KEY", "privada")
    monkeypatch.setattr(config, "SENDCLOUD_REMITENTE", '{"name":"Casi Tú 3D","address_line_1":"Calle 2",'
                        '"city":"Madrid","postal_code":"28001","country_code":"ES"}')
    declaraciones = []

    def proveedor(metodo, ruta, **kw):
        if ruta == "/shipping-options":
            c = {"price":{"total":{"value":"9.99","currency":"EUR"}}}
            return httpx.Response(200, json={"data":[
                {"code":"sendcloud:letter","name":"Sin franqueo","quotes":[c]},
                {"code":"correos:standard","name":"Correos","quotes":[c],"requirements":{"export_documents":True}},
            ]})
        if ruta == "/parcels/43/documents/customs-declaration":
            return httpx.Response(200,content=b"%PDF-demo")
        assert ruta == "/shipments/announce"
        declaraciones.append(kw["json"])
        return httpx.Response(201,json={"data":{"parcels":[{"id":43,"tracking_number":"PRUEBA-IC"}]}})

    monkeypatch.setattr(expedicion, "_api", proveedor)
    entrar(cliente)
    opciones = cliente.post("/api/pedidos/510/etiqueta/tarifas",
                            json={"gramos":500,"largo":20,"ancho":10,"alto":10}).json()
    assert len(opciones) == 1 and opciones[0]["requiere_aduana"]
    confirmar = {"confirmacion": opciones[0]["confirmacion"]}
    assert cliente.post("/api/pedidos/510/etiqueta", json=confirmar).status_code == 422
    aduana = {"factura":"FAC-TEST","fecha_factura":"2026-12-10","nif_destinatario":"TEST001",
              "articulos":[{"linea":p["lineas"][0]["id"],"descripcion":"Figura de resina de prueba",
                            "codigo_sa":"000000","origen":"ES","peso_gramos":200,"valor_unitario":"18.50"}]}
    r = cliente.post("/api/pedidos/510/etiqueta", json={**confirmar,"aduana":aduana})
    assert r.status_code == 200 and r.json()["requiere_aduana"] == 1
    assert declaraciones[0]["customs_information"]["invoice_number"] == "FAC-TEST"
    assert declaraciones[0]["customs_information"]["tax_numbers"]["receiver"][0]["value"] == "TEST001"
    assert declaraciones[0]["parcels"][0]["parcel_items"][0]["weight"]["value"] == "0.200"
    assert cliente.get("/api/pedidos/510/etiqueta?tipo=customs-declaration").content == b"%PDF-demo"
