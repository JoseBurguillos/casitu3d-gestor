"""Tarifas y etiquetas de Sendcloud. El albarán del pedido se imprime aparte."""
import json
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


def configurada() -> bool:
    return bool(config.SENDCLOUD_PUBLIC_KEY and config.SENDCLOUD_SECRET_KEY and config.SENDCLOUD_REMITENTE)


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
        if requisitos.get("is_service_point_required") or requisitos.get("export_documents"):
            continue
        cotizaciones = opcion.get("quotes") or []
        if not cotizaciones:
            continue
        total = (cotizaciones[0].get("price") or {}).get("total")
        if not total or total.get("value") is None or not total.get("currency"):
            continue
        seleccion = {"code": opcion["code"], "contract": (opcion.get("contract") or {}).get("id"),
                     "name": opcion["name"], "total": total}
        tarifas.append({**seleccion, "confirmacion": firma.dumps([p["id"], usuario, bulto, seleccion, _entrega(p)])})
    return sorted(tarifas, key=lambda x: Decimal(str(x["total"]["value"])))[:12]


def crear(p, bulto, seleccion):
    with compra:
        existente = obtener(p["id"])
        if existente:
            return existente
        # Si la red falla tras el cargo, Sendcloud devuelve el envío ya creado al repetir esta referencia.
        config_envio = {"shipping_option_code": seleccion["code"]}
        if seleccion["contract"]:
            config_envio["contract_id"] = seleccion["contract"]
        r = _api("POST", "/shipments/announce", aceptar_existente=True, json={
            "external_reference_id": f"casitu3d-taller-{p['id']}",
            "order_number": str(p["id"]), "to_address": _entrega(p), "from_address": _remitente(),
            "label_details": {"mime_type": "application/pdf", "dpi": 72},
            "ship_with": {"type": "shipping_option_code", "properties": config_envio}, "parcels": [bulto],
        }).json()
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
            con.execute("INSERT INTO etiquetas VALUES (?, ?, ?, ?, ?)",
                        (p["id"], seleccion["name"], int(parcela["id"]), seguimiento, transportista))
            if seguimiento:
                con.execute("UPDATE pedidos SET seguimiento=? WHERE id=?", (seguimiento, p["id"]))
        return obtener(p["id"])


def documento(bulto):
    respuesta = _api("GET", f"/parcels/{bulto}/documents/label", headers={"Accept": "application/pdf"})
    if not respuesta.content.startswith(b"%PDF-"):
        raise ValueError("La etiqueta todavía no está disponible en Sendcloud.")
    return respuesta.content
