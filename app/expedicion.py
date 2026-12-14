"""Tarifas y etiquetas de Sendcloud. El albarán del pedido se imprime aparte."""
import json
import re
from decimal import Decimal
from threading import Lock

import httpx
from itsdangerous import URLSafeTimedSerializer

from . import config, db

BASE = "https://panel.sendcloud.sc/api/v3"
firma = URLSafeTimedSerializer(config.SECRET_KEY, salt="sendcloud-etiqueta")
compra = Lock()


def iniciar():
    with db.conectar() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS etiquetas (
            pedido_id INTEGER PRIMARY KEY REFERENCES pedidos(id) ON DELETE CASCADE,
            servicio TEXT NOT NULL, bulto INTEGER NOT NULL, seguimiento TEXT NOT NULL,
            transportista TEXT NOT NULL
        )""")
        columnas = {r["name"] for r in con.execute("PRAGMA table_info(etiquetas)")}
        if "requiere_aduana" not in columnas:
            con.execute("ALTER TABLE etiquetas ADD COLUMN requiere_aduana INTEGER NOT NULL DEFAULT 0")


def configurada() -> bool:
    return bool(config.SENDCLOUD_PUBLIC_KEY and config.SENDCLOUD_SECRET_KEY and config.SENDCLOUD_REMITENTE)


def fuera_de_la_peninsula(direccion: dict) -> bool:
    pais = str(direccion.get("countryCode") or "").upper()
    codigo = str(direccion.get("zip") or "").strip()
    if pais and pais != "ES":
        return True
    if pais == "ES" and re.fullmatch(r"[0-9]{5}", codigo):
        return int(codigo[:2]) in {7, 35, 38, 51, 52}
    return False


def obtener(pedido_id):
    with db.conectar() as con:
        etiqueta = con.execute("SELECT * FROM etiquetas WHERE pedido_id=?", (pedido_id,)).fetchone()
        return dict(etiqueta) if etiqueta else None


def _api(metodo, ruta, *, aceptar_existente=False, **kw):
    respuesta = httpx.request(metodo, BASE + ruta, auth=(config.SENDCLOUD_PUBLIC_KEY, config.SENDCLOUD_SECRET_KEY),
                              timeout=45, **kw)
    if respuesta.status_code == 409 and aceptar_existente:
        return respuesta
    respuesta.raise_for_status()
    return respuesta


def _entrega(p):
    d = p["direccion"]
    if not all(d.get(k) for k in ("address1", "city", "zip", "countryCode")):
        raise ValueError("Completa la dirección de entrega antes de pedir una etiqueta.")
    valores = {
        "name": f"{p['nombre']} {p['apellidos'] or ''}".strip(), "address_line_1": d["address1"],
        "address_line_2": d.get("address2"), "company_name": d.get("company"),
        "postal_code": d["zip"], "city": d["city"], "country_code": d["countryCode"],
        "state_province_code": d.get("provinceCode"), "phone_number": d.get("phone"), "email": p["email"]
    }
    return {k: v for k, v in valores.items() if v}


def _remitente():
    if not configurada():
        raise ValueError("Falta conectar el contrato de transporte de Sendcloud.")
    datos = json.loads(config.SENDCLOUD_REMITENTE)
    if not isinstance(datos, dict) or not all(datos.get(k) for k in ("name", "address_line_1", "postal_code",
                                                                    "city", "country_code")):
        raise ValueError("La dirección remitente de Sendcloud está incompleta.")
    return datos


def _datos_tarifa(p, bulto):
    d, remitente = _entrega(p), _remitente()
    campos = ("address_line_1", "postal_code", "city", "country_code", "state_province_code", "house_number")
    return {"from_address": {k: remitente[k] for k in campos if remitente.get(k)},
            "to_address": {k: d[k] for k in campos if d.get(k)}, "parcels": [bulto], "calculate_quotes": True}


def cotizar(p, bulto, usuario):
    if p["oculto"] or p["fase"] >= 5:
        raise ValueError("El pedido ya está enviado u oculto.")
    if obtener(p["id"]):
        raise ValueError("Este pedido ya tiene una etiqueta comprada.")
    r = _api("POST", "/shipping-options", json=_datos_tarifa(p, bulto)).json()
    tarifas = []
    for opcion in r.get("data") or []:
        requisitos = opcion.get("requirements") or {}
        if requisitos.get("is_service_point_required") or opcion.get("code") == "sendcloud:letter":
            continue
        if "to_telephone" in (requisitos.get("fields") or []) and not p["direccion"].get("phone"):
            continue
        cotizaciones = opcion.get("quotes") or []
        if not cotizaciones:
            continue
        total = (cotizaciones[0].get("price") or {}).get("total")
        if not total or total.get("value") is None or not total.get("currency"):
            continue
        seleccion = {"code": opcion["code"], "contract": (opcion.get("contract") or {}).get("id"),
                     "name": opcion["name"], "total": total,
                     "requiere_aduana": bool(requisitos.get("export_documents"))}
        tarifas.append({**seleccion, "confirmacion": firma.dumps([p["id"], usuario, bulto, seleccion, _entrega(p)])})
    return sorted(tarifas, key=lambda x: Decimal(str(x["total"]["value"])))[:12]


def crear(p, bulto, seleccion, aduana=None):
    with compra:
        existente = obtener(p["id"])
        if existente:
            return existente
        # Si la red falla tras el cargo, Sendcloud devuelve el envío ya creado al repetir esta referencia.
        config_envio = {"shipping_option_code": seleccion["code"]}
        if seleccion["contract"]:
            config_envio["contract_id"] = seleccion["contract"]
        if bool(seleccion.get("requiere_aduana")) != bool(aduana):
            raise ValueError("Revisa si esta tarifa requiere declaración aduanera.")
        if aduana:
            bulto = {**bulto, "parcel_items": aduana["articulos"]}
        envio = {
            "external_reference_id": f"casitu3d-taller-{p['id']}",
            "order_number": str(p["id"]), "to_address": _entrega(p), "from_address": _remitente(),
            "label_details": {"mime_type": "application/pdf", "dpi": 72},
            "ship_with": {"type": "shipping_option_code", "properties": config_envio}, "parcels": [bulto],
        }
        if aduana:
            envio["customs_information"] = aduana["declaracion"]
        r = _api("POST", "/shipments/announce", aceptar_existente=True, json=envio).json()
        datos = r.get("data") or {}
        parcelas = datos.get("parcels") or []
        if not parcelas or not parcelas[0].get("id"):
            raise ValueError("Sendcloud no devolvió el envío. Comprueba el pedido en Sendcloud antes de repetir.")
        parcela = parcelas[0]
        if (parcela.get("status") or {}).get("code") in {"ANNOUNCEMENT_FAILED", "ANNOUNCEMENT_ERROR"}:
            raise ValueError("El transportista rechazó el envío. Revisa los datos y la dirección.")
        seguimiento = parcela.get("tracking_number") or ""
        transportista = (datos.get("carrier") or {}).get("name") or ""
        with db.conectar() as con:
            con.execute("INSERT INTO etiquetas (pedido_id, servicio, bulto, seguimiento, transportista, requiere_aduana) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (p["id"], seleccion["name"], int(parcela["id"]), seguimiento, transportista, int(bool(aduana))))
            if seguimiento:
                con.execute("UPDATE pedidos SET seguimiento=? WHERE id=?", (seguimiento, p["id"]))
        return obtener(p["id"])


def documento(bulto, tipo="label"):
    respuesta = _api("GET", f"/parcels/{bulto}/documents/{tipo}", headers={"Accept": "application/pdf"})
    if not respuesta.content.startswith(b"%PDF-"):
        raise ValueError("La etiqueta todavía no está disponible en Sendcloud.")
    return respuesta.content

def preparar_aduana(pedido: dict, datos: dict, bulto: dict) -> dict:
    lineas = {l["id"]: l for l in pedido["lineas"]}
    articulos = datos["articulos"]
    if not lineas or len(articulos) != len(lineas) or {a["linea"] for a in articulos} != lineas.keys():
        raise ValueError("Declara una línea aduanera por cada producto del pedido.")
    gramos = sum(a["peso_gramos"] * lineas[a["linea"]]["cantidad"] for a in articulos)
    if gramos > Decimal(bulto["weight"]["value"]) * 1000:
        raise ValueError("El peso de los artículos supera el peso total del bulto.")
    pais = pedido["direccion"]["countryCode"]
    codigo = str(pedido["direccion"].get("zip") or "")
    receptor = datos.get("nif_destinatario", "").strip()
    if pais == "ES" and codigo.startswith(("35", "38")) and not receptor:
        raise ValueError("Indica el NIF del destinatario para la declaración de Canarias.")
    impuestos = {"sender": [], "receiver": [], "importer_of_record": []}
    for campo, tipo in (("nif_remitente", "VAT"), ("eori_remitente", "EORI")):
        if datos.get(campo, "").strip():
            impuestos["sender"].append({"name": tipo, "country_code": _remitente()["country_code"],
                                       "value": datos[campo].strip()})
    if receptor:
        impuestos["receiver"].append({"name": datos["tipo_id_destinatario"], "country_code": pais, "value": receptor})
    declaracion = {"invoice_number": datos["factura"].strip(), "invoice_date": datos["fecha_factura"],
                   "export_reason": "commercial_goods", "export_type": datos["tipo_exportacion"]}
    if impuestos["sender"] or impuestos["receiver"]:
        declaracion["tax_numbers"] = impuestos
    return {"declaracion": declaracion, "articulos": [
        {"item_id": str(a["linea"]), "description": a["descripcion"].strip(), "quantity": lineas[a["linea"]]["cantidad"],
         "weight": {"value": f'{a["peso_gramos"] / 1000:.3f}', "unit": "kg"},
         "price": {"value": f'{Decimal(a["valor_unitario"]):.2f}', "currency": "EUR"},
         "hs_code": a["codigo_sa"], "origin_country": a["origen"].upper()}
        for a in articulos]}
