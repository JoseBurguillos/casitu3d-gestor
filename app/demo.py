"""Carga pedidos de ejemplo y un usuario de pruebas (solo para desarrollo).

Uso:  python -m app.demo
La contraseña del usuario de pruebas se guarda en datos/CREDENCIALES-DEV.txt (no se sube a git).
"""
import secrets
from datetime import date, timedelta

from . import auth, config, db


def _pedido(id_, nombre, apellidos, ciudad, personalizado, fase, dias_limite, lineas, modelo=None, nota=""):
    hoy = date.today()
    hasta = hoy + timedelta(days=dias_limite)
    desde = hasta - timedelta(days=7)
    creado = hasta - timedelta(days=21)
    return ({"id": id_, "shopify_id": None, "nombre": nombre, "apellidos": apellidos,
             "email": f"{nombre.lower()}@ejemplo.com", "ciudad": ciudad, "creado": creado,
             "personalizado": int(personalizado), "fase": fase,
             "modelo": modelo or ("revisar" if personalizado and fase == 0 else "aprobado" if personalizado else None),
             "envio_desde": desde, "envio_hasta": hasta, "total": sum(l["precio"] for l in lineas), "nota": nota},
            lineas)


def L(producto, variante="", precio=25.0):
    return {"producto": producto, "variante": variante, "precio": precio}


EJEMPLOS = [
    (1047, "Ana", "Torres", "Valencia", True, 0, 2, [L("Pareja 3D personalizada", "Con caja (+9,99 €)", 54.99)],
     None, "Quiere el pelo de Leo más oscuro que en la foto 2."),
    (1049, "Iván", "Mora", "Bilbao", True, 0, 4, [L("Mascota 3D personalizada", "Sin caja")], "generando"),
    (1053, "Nuria", "Blanco", "Alicante", True, 0, 6, [L("Funko Pop personalizado desde foto", "Con caja (+9,99 €)", 44.99)]),
    (1045, "Pedro", "Sanz", "Zaragoza", True, 2, -1, [L("Funko Pop personalizado desde foto", "Sin caja", 29.99)]),
    (1051, "Laura", "Gómez", "Sevilla", True, 2, 5, [L("Funko Pop personalizado desde foto", "Sin caja", 29.99)]),
    (1048, "Lucía", "Vega", "Málaga", False, 2, 3, [L("Quevedo – El Baifo", "Con caja", 34.99)]),
    (1052, "Carlos", "Ruiz", "Madrid", False, 2, 7, [L("Clarent", "Sin caja"), L("Llavero personalizado", "", 5.0)]),
    (1043, "Marta", "Gil", "Granada", True, 3, 0, [L("Pareja 3D personalizada", "Sin caja", 35.0)]),
    (1050, "Diego", "Ramos", "Toledo", False, 3, 9, [L("LUCHO RK Y LA PANTERA", "Con caja (+9,99 €)", 34.99)]),
    (1041, "Jorge", "León", "Barcelona", False, 4, 0, [L("Clarent", "Con caja", 34.99)]),
    (1040, "Sara", "Ruiz", "Murcia", True, 4, 0, [L("Mascota 3D personalizada", "Con caja (+9,99 €)", 34.99)]),
    (1038, "Elena", "Cruz", "Valladolid", False, 5, -2, [L("Quevedo – El Baifo", "Sin caja")]),
]


def main():
    db.iniciar()
    if db.hay_pedidos():
        print("Ya hay pedidos en la base de datos; no cargo ejemplos.")
    else:
        for e in EJEMPLOS:
            pedido, lineas = _pedido(*e)
            db.crear_pedido(pedido, lineas)
            db.anotar(pedido["id"], "Pedido recibido de Shopify", "Sistema")
            if pedido["fase"] == 5:
                db.actualizar_pedido(pedido["id"], {"enviado_el": (date.today() - timedelta(days=2)).isoformat(),
                                                    "seguimiento": "PQ4A1B2C3D4E5"})
        print(f"Cargados {len(EJEMPLOS)} pedidos de ejemplo.")
    if not db.obtener_usuario("pruebas"):
        clave = secrets.token_urlsafe(12)
        db.crear_usuario("pruebas", "Pruebas", auth.cifrar(clave))
        (config.DATOS / "CREDENCIALES-DEV.txt").write_text(
            f"Usuario de pruebas (solo desarrollo)\nusuario: pruebas\ncontraseña: {clave}\n", encoding="utf-8")
        print("Usuario de pruebas creado. Credenciales en datos/CREDENCIALES-DEV.txt")


if __name__ == "__main__":
    main()
