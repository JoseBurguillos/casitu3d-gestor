from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app import config, db, fechas, main
from app.main import vista_cliente

from .conftest import entrar


def nuevo_pedido(id_=1047, personalizado=True, fase=0):
    db.crear_pedido({"id": id_, "nombre": "Ana María", "apellidos": "Torres", "email": "ana@ejemplo.com",
                     "ciudad": "Valencia", "creado": date(2026, 12, 1), "personalizado": int(personalizado),
                     "fase": fase, "modelo": "revisar" if personalizado else None,
                     "envio_desde": date(2026, 12, 15), "envio_hasta": date(2026, 12, 22), "total": 54.99},
                    [{"producto": "Pareja 3D personalizada", "variante": "Con caja", "precio": 54.99}])


# --- Fechas -----------------------------------------------------------------
def test_laborables_saltan_fin_de_semana():
    viernes = date(2026, 11, 27)
    assert fechas.sumar_laborables(viernes, 1) == date(2026, 11, 30)  # lunes
    assert fechas.sumar_laborables(viernes, 5) == date(2026, 12, 4)


def test_laborables_saltan_festivos():
    # Tras el viernes 4 de diciembre, el lunes 7 y el martes 8 son festivos: el siguiente es el miércoles 9.
    assert fechas.sumar_laborables(date(2026, 12, 4), 1) == date(2026, 12, 9)


def test_plazo_10_a_15_laborables():
    desde, hasta = fechas.rango_envio(date(2026, 12, 1), 10, 15)       # martes
    assert desde == date(2026, 12, 17) and hasta == date(2026, 12, 24)


def test_pedido_atrasado_no_promete_fecha_pasada():
    e = fechas.estimacion(1, date(2026, 12, 1), date(2026, 12, 3), None, date(2026, 12, 10), 1, 3)
    assert e["envio_desde"] > date(2026, 12, 10)


# --- Acceso -----------------------------------------------------------------
def test_panel_pide_sesion(cliente):
    assert cliente.get("/api/pedidos").status_code == 401


def test_clave_incorrecta(cliente):
    assert cliente.post("/api/login", json={"usuario": "socio", "clave": "mal"}).status_code == 401


def test_bloqueo_tras_varios_fallos(cliente):
    for _ in range(5):
        cliente.post("/api/login", json={"usuario": "socio", "clave": "mal"})
    assert cliente.post("/api/login", json={"usuario": "socio", "clave": "mal"}).status_code == 429


# --- Pedidos ----------------------------------------------------------------
def test_mover_fase_aprueba_modelo_y_anota(cliente):
    nuevo_pedido()
    entrar(cliente)
    p = cliente.patch("/api/pedidos/1047", json={"fase": 2}).json()
    assert p["fase"] == 2 and p["modelo"] == "aprobado"
    textos = [a["texto"] for a in p["actividad"]]
    assert "Pasó a Imprimiendo" in textos and "Modelo aprobado" in textos
    assert p["actividad"][0]["usuario"] == "Socio"


def test_enviar_y_ocultar(cliente):
    nuevo_pedido()
    entrar(cliente)
    p = cliente.patch("/api/pedidos/1047", json={"fase": 5}).json()
    assert p["enviado_el"] == datetime.now(ZoneInfo(config.ZONA_HORARIA)).date().isoformat()
    p = cliente.patch("/api/pedidos/1047", json={"oculto": True}).json()
    assert p["oculto"] is True
    # si vuelve a producción, deja de estar oculto
    p = cliente.patch("/api/pedidos/1047", json={"fase": 3}).json()
    assert p["oculto"] is False and p["enviado_el"] is None


def test_enviado_guarda_la_fecha_de_madrid_y_la_mantiene_al_ocultarlo(cliente, monkeypatch):
    class Reloj(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc).astimezone(tz)

    nuevo_pedido(fase=4)
    entrar(cliente)
    monkeypatch.setattr(main, "datetime", Reloj)
    p = cliente.patch("/api/pedidos/1047", json={"fase": 5}).json()
    assert p["enviado_el"] == "2026-12-11"
    p = cliente.patch("/api/pedidos/1047", json={"oculto": True}).json()
    assert p["enviado_el"] == "2026-12-11"


def test_catalogo_no_va_a_revisar_modelo(cliente):
    nuevo_pedido(personalizado=False, fase=1)
    entrar(cliente)
    assert cliente.patch("/api/pedidos/1047", json={"fase": 0}).status_code == 400


# --- Seguimiento público ----------------------------------------------------
def test_seguimiento_sin_datos_personales(cliente):
    nuevo_pedido()
    r = cliente.get("/api/seguimiento/1047")
    assert r.status_code == 200
    datos = r.json()
    assert datos["nombre"] == "Ana"                       # solo el nombre de pila
    texto = r.text
    for privado in ("Torres", "ana@ejemplo.com", "Valencia", "María"):
        assert privado not in texto
    assert datos["productos"][0]["producto"] == "Pareja 3D personalizada"


def test_seguimiento_acepta_almohadilla_y_da_404(cliente):
    nuevo_pedido()
    assert cliente.get("/api/seguimiento/%231047").status_code == 200
    assert cliente.get("/api/seguimiento/9999").status_code == 404
    assert cliente.get("/api/seguimiento/abc").status_code == 404


def test_pasos_cliente(cliente):
    nuevo_pedido(fase=3)
    v = vista_cliente(db.obtener_pedido(1047), hoy=date(2026, 12, 2))
    estados = {s["nombre"]: s["estado"] for s in v["pasos"]}
    assert estados["Diseñando tu figura"] == "hecho" and estados["Pintando"] == "actual"
    assert v["envio"] == {"desde": "2026-12-15", "hasta": "2026-12-22"}

    nuevo_pedido(id_=2000, personalizado=False, fase=1)
    v = vista_cliente(db.obtener_pedido(2000), hoy=date(2026, 12, 2))
    assert "Diseñando tu figura" not in [s["nombre"] for s in v["pasos"]]


def test_usuario_del_taller_por_variables(monkeypatch):
    from fastapi.testclient import TestClient

    from app import auth, config
    from app.main import app
    monkeypatch.setattr(config, "PANEL_USUARIO", "taller")
    monkeypatch.setattr(config, "PANEL_CLAVE_HASH", auth.cifrar("clave-del-taller-1"))
    with TestClient(app) as c:
        assert c.post("/api/login", json={"usuario": "taller", "clave": "clave-del-taller-1"}).status_code == 200


# --- Caja hecha ---------------------------------------------------------------
def test_caja_solo_en_productos_con_caja(cliente):
    db.crear_pedido({"id": 3000, "nombre": "Leo", "creado": date(2026, 12, 1), "personalizado": 0, "fase": 1,
                     "envio_desde": date(2026, 12, 15), "envio_hasta": date(2026, 12, 22), "total": 60},
                    [{"producto": "Quevedo – El Baifo", "variante": "Con caja", "precio": 34.99},
                     {"producto": "Clarent", "variante": "Sin caja", "precio": 25},
                     {"producto": "Pack", "variante": "", "precio": 10, "atributos": {"Caja incluida": "Sí (+€9,99)"}}])
    entrar(cliente)
    lineas = cliente.get("/api/pedidos").json()[0]["lineas"]
    assert [l["lleva_caja"] for l in lineas] == [True, False, True]
    con_caja, sin_caja = lineas[0]["id"], lineas[1]["id"]

    p = cliente.put(f"/api/pedidos/3000/lineas/{con_caja}/caja", json={"hecha": True}).json()
    assert p["lineas"][0]["caja_hecha"] is True
    assert p["actividad"][0]["texto"] == "Caja hecha: Quevedo – El Baifo"
    assert cliente.put(f"/api/pedidos/3000/lineas/{sin_caja}/caja", json={"hecha": True}).status_code == 400


def test_caja_no_sale_en_el_seguimiento(cliente):
    db.crear_pedido({"id": 3001, "nombre": "Leo", "creado": date(2026, 12, 1), "personalizado": 0, "fase": 1,
                     "envio_desde": date(2026, 12, 15), "envio_hasta": date(2026, 12, 22), "total": 35},
                    [{"producto": "Clarent", "variante": "Con caja", "precio": 34.99}])
    datos = cliente.get("/api/seguimiento/3001").json()
    assert "caja_hecha" not in str(datos) and datos["productos"][0]["variante"] == "Con caja"


# --- Modelo solo para figuras personalizadas --------------------------------
def test_catalogo_no_admite_modelo(cliente):
    nuevo_pedido(id_=4000, personalizado=False, fase=1)
    entrar(cliente)
    assert cliente.patch("/api/pedidos/4000", json={"modelo": "revisar"}).status_code == 400
    assert cliente.patch("/api/pedidos/4000", json={"fase": 0}).status_code == 400


def test_pedido_mixto_marca_que_producto_es_personalizado(cliente):
    db.crear_pedido({"id": 4001, "nombre": "Dani", "creado": date(2026, 11, 30), "personalizado": 1, "fase": 0,
                     "modelo": "revisar", "envio_desde": date(2026, 12, 14), "envio_hasta": date(2026, 12, 21), "total": 70},
                    [{"producto": "Funko Pop personalizado desde foto", "variante": "Sin caja",
                      "atributos": {"Foto principal": "https://cdn.shopify.com/s/files/1/0/uploads/x.jpg"}},
                     {"producto": "Quevedo – El Baifo", "variante": "Con caja", "atributos": {"Caja incluida": "Sí"}}])
    entrar(cliente)
    lineas = cliente.get("/api/pedidos").json()[0]["lineas"]
    assert [l["personalizada"] for l in lineas] == [True, False]


# --- Fase "Por imprimir" -------------------------------------------------------
def test_catalogo_entra_en_por_imprimir_y_no_toca_shopify(cliente, monkeypatch):
    from app import fases, shopify
    llamadas = []
    monkeypatch.setattr(shopify, "configurado", lambda: True)
    monkeypatch.setattr(shopify, "reportar_fase", lambda *a: llamadas.append(a))
    pedido, lineas = shopify.construir_pedido(numero=5000, shopify_id="gid://shopify/Order/5000", creado=date(2026, 12, 1),
                                              nombre="Ana", apellidos="", email="", ciudad="", total=25,
                                              lineas=[{"producto": "Clarent", "variante": "Sin caja", "atributos": {}}])
    assert pedido["fase"] == fases.POR_IMPRIMIR
    db.crear_pedido(pedido, lineas)
    entrar(cliente)
    v = cliente.get("/api/seguimiento/5000").json()
    assert [s["nombre"] for s in v["pasos"] if s["estado"] == "actual"] == ["Pedido recibido"]
    cliente.patch("/api/pedidos/5000", json={"fase": fases.IMPRIMIENDO})
    assert len(llamadas) == 1                  # solo al empezar a imprimir pasa a "En curso"


def test_migracion_de_fases_antiguas(tmp_path, monkeypatch):
    import sqlite3
    from app import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "vieja.db")
    con = sqlite3.connect(config.DB_PATH)
    con.executescript(db.ESQUEMA)
    for i, (pers, fase, acts) in enumerate([(0, 1, 1), (0, 1, 3), (1, 0, 1), (1, 4, 2)]):
        con.execute("INSERT INTO pedidos (id, nombre, creado, personalizado, fase, envio_desde, envio_hasta) "
                    "VALUES (?, 'x', '2026-11-20', ?, ?, '2026-12-04', '2026-12-11')", (i, pers, fase))
        for _ in range(acts):
            con.execute("INSERT INTO actividad (pedido_id, texto, momento) VALUES (?, 't', 'm')", (i,))
    con.commit(); con.close()
    db.iniciar()
    fases_nuevas = [p["fase"] for p in sorted(db.listar_pedidos(), key=lambda p: p["id"])]
    # catálogo sin tocar -> Por imprimir; catálogo movido a mano -> sigue Imprimiendo; revisar igual; enviado 4->5
    assert fases_nuevas == [1, 2, 0, 5]
    db.iniciar()                                  # no se vuelve a aplicar
    assert [p["fase"] for p in sorted(db.listar_pedidos(), key=lambda p: p["id"])] == [1, 2, 0, 5]


def test_panel_sin_copias_viejas(cliente):
    assert cliente.get("/panel/app.js").headers["cache-control"] == "no-cache"
    assert cliente.get("/seguimiento").headers["cache-control"] == "no-cache"
