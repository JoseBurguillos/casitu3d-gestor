"""Base de datos SQLite. Para dos personas y unos pocos pedidos al día es más que suficiente."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import config
from .fases import ENVIADO

ESQUEMA = """
CREATE TABLE IF NOT EXISTS usuarios (
    id INTEGER PRIMARY KEY,
    usuario TEXT UNIQUE NOT NULL,
    nombre TEXT NOT NULL,
    hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pedidos (
    id INTEGER PRIMARY KEY,              -- número de pedido de Shopify (1047)
    shopify_id TEXT UNIQUE,
    nombre TEXT NOT NULL,                -- nombre de pila: lo único personal que ve el cliente
    apellidos TEXT DEFAULT '',
    email TEXT DEFAULT '',
    ciudad TEXT DEFAULT '',
    creado TEXT NOT NULL,                -- fecha del pedido (AAAA-MM-DD)
    personalizado INTEGER NOT NULL DEFAULT 0,
    fase INTEGER NOT NULL DEFAULT 1,     -- ver app/fases.py: 0 revisar modelo, 1 por imprimir … 5 enviado
    modelo TEXT,                         -- generando | revisar | aprobado | NULL
    oculto INTEGER NOT NULL DEFAULT 0,
    envio_desde TEXT NOT NULL,           -- rango de envío prometido al comprar
    envio_hasta TEXT NOT NULL,
    enviado_el TEXT,
    seguimiento TEXT DEFAULT '',         -- número de seguimiento del transportista
    total REAL DEFAULT 0,
    nota TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS lineas (
    id INTEGER PRIMARY KEY,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
    producto TEXT NOT NULL,
    variante TEXT DEFAULT '',
    cantidad INTEGER NOT NULL DEFAULT 1,
    precio REAL DEFAULT 0,
    atributos TEXT DEFAULT '{}'          -- lo que rellena el cliente: fotos, instrucciones, color de la base…
);
CREATE TABLE IF NOT EXISTS actividad (
    id INTEGER PRIMARY KEY,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
    texto TEXT NOT NULL,
    usuario TEXT DEFAULT '',
    momento TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
"""


@contextmanager
def conectar():
    con = sqlite3.connect(config.DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    finally:
        con.close()


MIGRACIONES = [("lineas", "atributos", "TEXT DEFAULT '{}'"),
               ("pedidos", "shopify_enviado", "INTEGER NOT NULL DEFAULT 0"),    # ya "Preparado" en Shopify
               ("pedidos", "shopify_fulfillment", "TEXT DEFAULT ''"),           # id de esa preparación
               ("pedidos", "shopify_seguimiento", "TEXT DEFAULT ''"),           # nº de seguimiento ya avisado
               ("lineas", "caja_hecha", "INTEGER NOT NULL DEFAULT 0"),
               ("lineas", "shopify_linea", "TEXT NOT NULL DEFAULT ''"),
               ("lineas", "imagen", "TEXT NOT NULL DEFAULT ''"),
               ("lineas", "fase_producto", "INTEGER"),
               ("pedidos", "fase_actualizada", "TEXT"),
               ("pedidos", "limite_manual", "INTEGER NOT NULL DEFAULT 0"),
               ("pedidos", "direccion", "TEXT NOT NULL DEFAULT '{}'")
               ]


def es_personalizada(titulo: str, atributos: dict) -> bool:
    """Figura personalizada: el cliente subió fotos o el producto lo dice en el nombre.
    Las de catálogo (Lucho RK, Quevedo, Clarent…) tienen un modelo fijo que nunca se regenera."""
    if any("/uploads/" in str(v) for v in atributos.values()):
        return True
    t = (titulo or "").lower()
    return "personaliz" in t and "no personaliz" not in t


def lleva_caja(variante: str, atributos: dict) -> bool:
    """El producto lleva caja si la variante es 'Con caja…' o el cliente marcó 'Caja incluida: Sí'."""
    if "con caja" in (variante or "").lower():
        return True
    incluida = str(atributos.get("Caja incluida", "")).strip().lower()
    return incluida.startswith(("sí", "si"))


def iniciar():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with conectar() as con:
        con.executescript(ESQUEMA)
        for tabla, columna, tipo in MIGRACIONES:
            cols = {r["name"] for r in con.execute(f"PRAGMA table_info({tabla})")}
            if columna not in cols:
                con.execute(f"ALTER TABLE {tabla} ADD COLUMN {columna} {tipo}")
        _migrar_fases(con)
        con.execute("""UPDATE pedidos SET fase_actualizada=(
            SELECT MAX(momento) FROM actividad a WHERE a.pedido_id=pedidos.id AND a.texto LIKE 'Pasó a %'
        ) WHERE fase_actualizada IS NULL AND fase > 0""")


def _migrar_fases(con):
    """v2: nueva fase 'Por imprimir' (1). Las fases antiguas 1..4 pasan a 2..5.
    Los pedidos de catálogo que la app puso sola en 'Imprimiendo' (nadie los movió) van a 'Por imprimir'."""
    if con.execute("SELECT 1 FROM ajustes WHERE clave = 'version_fases'").fetchone():
        return
    con.execute("UPDATE pedidos SET fase = fase + 1 WHERE fase >= 1")
    con.execute("""UPDATE pedidos SET fase = 1 WHERE fase = 2 AND personalizado = 0
                   AND (SELECT COUNT(*) FROM actividad a WHERE a.pedido_id = pedidos.id) <= 1""")
    con.execute("INSERT INTO ajustes (clave, valor) VALUES ('version_fases', '2')")


# --- Ajustes --------------------------------------------------------------
def ajustes() -> dict:
    with conectar() as con:
        guardados = {r["clave"]: r["valor"] for r in con.execute("SELECT * FROM ajustes")}
    return {**config.AJUSTES_POR_DEFECTO, **guardados}


def guardar_ajustes(valores: dict):
    with conectar() as con:
        con.executemany("INSERT INTO ajustes (clave, valor) VALUES (?, ?) "
                        "ON CONFLICT(clave) DO UPDATE SET valor = excluded.valor",
                        [(k, str(v)) for k, v in valores.items()])


# --- Pedidos --------------------------------------------------------------
def _pedido(con, fila) -> dict:
    p = dict(fila)
    p["personalizado"] = bool(p["personalizado"])
    p["oculto"] = bool(p["oculto"])
    p["shopify_enviado"] = bool(p.get("shopify_enviado"))
    p["direccion"] = json.loads(p["direccion"])
    p["lineas"] = []
    for r in con.execute("SELECT id, producto, variante, cantidad, precio, atributos, caja_hecha, imagen, fase_producto, "
                         "shopify_linea FROM lineas WHERE pedido_id = ? AND cantidad > 0 ORDER BY id", (p["id"],)):
        at = json.loads(r["atributos"] or "{}")
        caja = lleva_caja(r["variante"], at)
        p["lineas"].append({**dict(r), "atributos": at, "lleva_caja": caja,
                            "caja_hecha": caja and bool(r["caja_hecha"]),
                            "personalizada": es_personalizada(r["producto"], at)})
    p["actividad"] = [dict(r) for r in con.execute(
        "SELECT texto, usuario, momento FROM actividad WHERE pedido_id = ? ORDER BY id DESC LIMIT 20", (p["id"],))]
    return p


def listar_pedidos() -> list[dict]:
    with conectar() as con:
        return [_pedido(con, f) for f in con.execute("SELECT * FROM pedidos ORDER BY envio_hasta, id")]


def obtener_pedido(pedido_id: int) -> dict | None:
    with conectar() as con:
        f = con.execute("SELECT * FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
        return _pedido(con, f) if f else None


CAMPOS_EDITABLES = {"fase", "modelo", "oculto", "nota", "seguimiento", "enviado_el",
                    "shopify_enviado", "shopify_fulfillment", "shopify_seguimiento", "nombre", "apellidos",
                    "ciudad", "email", "direccion", "envio_desde", "envio_hasta", "total", "personalizado", "limite_manual"}


def actualizar_pedido(pedido_id: int, cambios: dict):
    cambios = {k: v for k, v in cambios.items() if k in CAMPOS_EDITABLES}
    if not cambios:
        return
    if "direccion" in cambios:
        cambios["direccion"] = json.dumps(cambios["direccion"], ensure_ascii=False)
    sets = ", ".join(f"{k} = ?" for k in cambios)
    with conectar() as con:
        if "fase" in cambios:
            con.execute("UPDATE pedidos SET fase_actualizada=? WHERE id=? AND fase<>?",
                        (datetime.now(ZoneInfo(config.ZONA_HORARIA)).isoformat(), pedido_id, cambios["fase"]))
        con.execute(f"UPDATE pedidos SET {sets} WHERE id = ?", (*cambios.values(), pedido_id))


def cambiar_fase_producto(pedido_id: int, linea_id: int, fase: int | None) -> str | None:
    with conectar() as con:
        fila = con.execute("UPDATE lineas SET fase_producto=? WHERE pedido_id=? AND id=? AND cantidad>0 "
                           "RETURNING producto", (fase, pedido_id, linea_id)).fetchone()
        if fila:
            con.execute("UPDATE pedidos SET fase_actualizada=? WHERE id=?",
                        (datetime.now(ZoneInfo(config.ZONA_HORARIA)).isoformat(), pedido_id))
        return fila["producto"] if fila else None


def marcar_caja(pedido_id: int, linea_id: int, hecha: bool) -> str | None:
    """Marca o desmarca la caja de un producto. Devuelve el nombre del producto, o None si no lleva caja."""
    with conectar() as con:
        r = con.execute("SELECT producto, variante, atributos FROM lineas WHERE id = ? AND pedido_id = ?",
                        (linea_id, pedido_id)).fetchone()
        if not r or not lleva_caja(r["variante"], json.loads(r["atributos"] or "{}")):
            return None
        con.execute("UPDATE lineas SET caja_hecha = ? WHERE id = ?", (int(hecha), linea_id))
        return r["producto"]


def anotar(pedido_id: int, texto: str, usuario: str = ""):
    with conectar() as con:
        con.execute("INSERT INTO actividad (pedido_id, texto, usuario, momento) VALUES (?, ?, ?, ?)",
                    (pedido_id, texto, usuario, datetime.now().isoformat(timespec="minutes")))


def crear_pedido(pedido: dict, lineas: list[dict]):
    """Guarda un pedido nuevo (lo usarán el webhook de Shopify y los datos de ejemplo)."""
    pedido = {**pedido, "direccion": json.dumps(pedido.get("direccion", {}), ensure_ascii=False)}
    campos = ["id", "shopify_id", "nombre", "apellidos", "email", "ciudad", "creado", "personalizado",
              "fase", "modelo", "envio_desde", "envio_hasta", "total", "nota", "direccion"]
    valores = [pedido.get(c) for c in campos]
    valores = [v.isoformat() if isinstance(v, date) else v for v in valores]
    with conectar() as con:
        con.execute(f"INSERT INTO pedidos ({', '.join(campos)}) VALUES ({', '.join('?' * len(campos))})", valores)
        for linea in lineas:
            _insertar_linea(con, pedido["id"], linea)


def _insertar_linea(con, pedido_id, linea):
    con.execute("INSERT INTO lineas (pedido_id, producto, variante, cantidad, precio, atributos, shopify_linea, imagen) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (pedido_id, linea["producto"], linea.get("variante") or "", linea.get("cantidad", 1),
                 linea.get("precio", 0), json.dumps(linea.get("atributos", {}), ensure_ascii=False),
                 linea.get("shopify_linea", ""), linea.get("imagen", "")))


def sincronizar_lineas(pedido_id: int, lineas: list[dict], completa: bool = False):
    """Retroalimenta identificadores e imágenes sin perder IDs y modelos del taller."""
    with conectar() as con:
        con.execute("BEGIN IMMEDIATE")
        anteriores = list(con.execute("SELECT * FROM lineas WHERE pedido_id=?", (pedido_id,)))
        usados = set()
        for l in lineas:
            gid = l.get("shopify_linea")
            if not gid:
                continue
            fila = next((r for r in anteriores if r["shopify_linea"] == gid), None)
            if fila is None:
                fila = next((r for r in anteriores if r["id"] not in usados and not r["shopify_linea"]
                             and r["producto"] == l["producto"] and r["variante"] == l["variante"]
                             and json.loads(r["atributos"] or "{}") == l["atributos"]), None)
            if fila:
                usados.add(fila["id"])
                con.execute("""UPDATE lineas SET shopify_linea=?, imagen=COALESCE(NULLIF(?, ''), imagen),
                            cantidad=?, precio=? WHERE id=?""",
                            (gid, l.get("imagen", ""), l["cantidad"], l["precio"], fila["id"]))
            elif completa and l["cantidad"] > 0:
                _insertar_linea(con, pedido_id, l)
        if completa:
            for r in anteriores:
                if r["shopify_linea"] and r["id"] not in usados:
                    con.execute("UPDATE lineas SET cantidad=0 WHERE id=?", (r["id"],))


def cambiar_fechas(pedido_id: int, desde: date, hasta: date) -> bool:
    """Cambia las fechas de envío. Devuelve True si eran distintas."""
    with conectar() as con:
        c = con.execute("UPDATE pedidos SET envio_desde = ?, envio_hasta = ? "
                        "WHERE id = ? AND limite_manual=0 AND (envio_desde <> ? OR envio_hasta <> ?)",
                        (desde.isoformat(), hasta.isoformat(), pedido_id, desde.isoformat(), hasta.isoformat()))
        return c.rowcount > 0


def pedidos_enviados_de_shopify(desde: date) -> list[dict]:
    with conectar() as con:
        return [dict(f) for f in con.execute(
            "SELECT id, shopify_id FROM pedidos WHERE fase=? AND creado>=? AND shopify_id<>'' ORDER BY creado DESC",
            (ENVIADO, desde.isoformat()))]


def guardar_fecha_original_envio(pedido_id: int, fecha: date) -> bool:
    marca = fecha.isoformat()
    with conectar() as con:
        r = con.execute(
            "UPDATE pedidos SET enviado_el=? WHERE id=? AND fase=? AND (enviado_el IS NULL OR enviado_el>?)",
            (marca, pedido_id, ENVIADO, marca))
        return r.rowcount > 0


def existe_pedido(pedido_id: int) -> bool:
    with conectar() as con:
        return con.execute("SELECT 1 FROM pedidos WHERE id = ?", (pedido_id,)).fetchone() is not None


def hay_pedidos() -> bool:
    with conectar() as con:
        return con.execute("SELECT 1 FROM pedidos LIMIT 1").fetchone() is not None


# --- Usuarios -------------------------------------------------------------
def crear_usuario(usuario: str, nombre: str, hash_: str):
    with conectar() as con:
        con.execute("INSERT INTO usuarios (usuario, nombre, hash) VALUES (?, ?, ?) "
                    "ON CONFLICT(usuario) DO UPDATE SET nombre = excluded.nombre, hash = excluded.hash",
                    (usuario.lower(), nombre, hash_))


def obtener_usuario(usuario: str) -> dict | None:
    with conectar() as con:
        f = con.execute("SELECT * FROM usuarios WHERE usuario = ?", (usuario.lower(),)).fetchone()
        return dict(f) if f else None
