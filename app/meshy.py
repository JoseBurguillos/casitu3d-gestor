"""Meshy: de la foto del cliente al boceto estilo Funko y al modelo 3D (GLB).

Flujo por cada figura personalizada:
  1. boceto   -> Creative Lab (Vinyl) Figure "prototype" a partir de la foto principal      (6 créditos)
  2. cambios  -> Image to Image sobre el último boceto con vuestras indicaciones (3 créditos)
                 y, con esa imagen, un boceto nuevo (6 créditos)
  3. modelo   -> Creative Lab "build" a partir del boceto aprobado: GLB                      (30 créditos)

Los enlaces de Meshy caducan a los 3 días, así que cada resultado se descarga a DATOS/modelos.
"""
import base64
import logging
import mimetypes
from datetime import datetime
from pathlib import Path

import httpx

from . import config, db

log = logging.getLogger("casitu3d.meshy")
BASE = "https://api.meshy.ai/openapi"
CARPETA = config.DATOS / "modelos"
CREDITOS = {"boceto": 6, "edicion": 3, "modelo": 30}
PENDIENTES = ("PENDING", "IN_PROGRESS")

# Indicaciones fijas que acompañan cada cambio pedido en el chat (colores de filamento del taller).
REGLAS_EDICION = (
    "Keep exactly the same character, pose and big-head vinyl collectible figure style. "
    "Plain light background. Use only these filament colors: white, skin tone, black and brown "
    "(red, yellow or navy blue only if essential). Blond hair must be white, never yellow. "
    "Apply ONLY these changes requested by the workshop (in Spanish): "
)


def configurado() -> bool:
    return bool(config.MESHY_API_KEY)


def _ruta_figura() -> str:
    return f"{BASE}/creative-lab/{config.MESHY_ESTILO}/v1"


def _pedir(metodo: str, url: str, **kw) -> dict:
    r = httpx.request(metodo, url, headers={"Authorization": f"Bearer {config.MESHY_API_KEY}"}, timeout=60, **kw)
    if r.status_code >= 400:
        try:
            detalle = r.json().get("message") or r.text
        except ValueError:
            detalle = r.text
        raise RuntimeError(f"Meshy respondió {r.status_code}: {str(detalle)[:200]}")
    return r.json() if r.content else {}


def saldo() -> dict:
    return _pedir("GET", f"{BASE}/v1/balance")


# --- Base de datos de modelos -----------------------------------------------
ESQUEMA = """
CREATE TABLE IF NOT EXISTS modelos (
    id INTEGER PRIMARY KEY,
    pedido_id INTEGER NOT NULL REFERENCES pedidos(id) ON DELETE CASCADE,
    linea_id INTEGER NOT NULL,
    tipo TEXT NOT NULL,                 -- boceto | edicion | modelo
    meshy_id TEXT DEFAULT '',
    estado TEXT NOT NULL DEFAULT 'PENDING',
    progreso INTEGER DEFAULT 0,
    instrucciones TEXT DEFAULT '',
    archivo TEXT DEFAULT '',            -- PNG del boceto o GLB del modelo, guardado en DATOS/modelos
    miniatura TEXT DEFAULT '',
    error TEXT DEFAULT '',
    creditos INTEGER DEFAULT 0,
    origen_id INTEGER,                  -- de qué boceto/edición sale
    creado TEXT NOT NULL
);
"""


def iniciar():
    with db.conectar() as con:
        con.executescript(ESQUEMA)


def _insertar(pedido_id, linea_id, tipo, meshy_id, instrucciones="", origen_id=None) -> int:
    with db.conectar() as con:
        cur = con.execute("INSERT INTO modelos (pedido_id, linea_id, tipo, meshy_id, instrucciones, creditos, origen_id, creado) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (pedido_id, linea_id, tipo, meshy_id, instrucciones, CREDITOS[tipo], origen_id,
                           datetime.now().isoformat(timespec="seconds")))
        return cur.lastrowid


def _actualizar(mid: int, **campos):
    with db.conectar() as con:
        con.execute(f"UPDATE modelos SET {', '.join(f'{k} = ?' for k in campos)} WHERE id = ?", (*campos.values(), mid))


def listar(pedido_id: int) -> list[dict]:
    with db.conectar() as con:
        return [dict(r) for r in con.execute("SELECT * FROM modelos WHERE pedido_id = ? ORDER BY id", (pedido_id,))]


def obtener(mid: int) -> dict | None:
    with db.conectar() as con:
        r = con.execute("SELECT * FROM modelos WHERE id = ?", (mid,)).fetchone()
        return dict(r) if r else None


def ultimo(pedido_id: int, linea_id: int, tipo: str, solo_listos=False) -> dict | None:
    filtro = " AND estado = 'SUCCEEDED' AND archivo != ''" if solo_listos else ""
    with db.conectar() as con:
        r = con.execute(f"SELECT * FROM modelos WHERE pedido_id = ? AND linea_id = ? AND tipo = ?{filtro} "
                        "ORDER BY id DESC LIMIT 1", (pedido_id, linea_id, tipo)).fetchone()
        return dict(r) if r else None


# --- Acciones -----------------------------------------------------------------
def foto_principal(linea: dict) -> str:
    fotos = [v for k, v in linea["atributos"].items() if str(v).startswith("http") and "/uploads/" in str(v)]
    principal = [v for k, v in linea["atributos"].items() if k.lower().startswith("foto principal")]
    return (principal or fotos or [""])[0]


def _data_uri(archivo: str) -> str:
    ruta = CARPETA / archivo
    tipo = mimetypes.guess_type(ruta.name)[0] or "image/png"
    return f"data:{tipo};base64,{base64.b64encode(ruta.read_bytes()).decode()}"


def generar_boceto(pedido_id: int, linea_id: int, imagen: str, origen_id: int | None = None, nota="") -> int:
    """imagen: URL pública de la foto o data URI de un boceto editado."""
    r = _pedir("POST", f"{_ruta_figura()}/prototype", json={"image_url": imagen, "name": f"Pedido {pedido_id}"})
    return _insertar(pedido_id, linea_id, "boceto", r["result"], nota, origen_id)


def pedir_cambio(pedido_id: int, linea_id: int, instrucciones: str) -> int:
    base = ultimo(pedido_id, linea_id, "boceto", solo_listos=True)
    if not base:
        raise ValueError("Todavía no hay un boceto terminado sobre el que pedir cambios")
    r = _pedir("POST", f"{BASE}/v1/image-to-image", json={
        "ai_model": config.MESHY_MODELO_IMAGEN, "prompt": REGLAS_EDICION + instrucciones,
        "reference_image_urls": [_data_uri(base["archivo"])]})
    return _insertar(pedido_id, linea_id, "edicion", r["result"], instrucciones, base["id"])


def crear_modelo(pedido_id: int, linea_id: int) -> int:
    base = ultimo(pedido_id, linea_id, "boceto", solo_listos=True)
    if not base:
        raise ValueError("Primero tiene que haber un boceto terminado")
    r = _pedir("POST", f"{_ruta_figura()}/build", json={"input_task_id": base["meshy_id"], "name": f"Pedido {pedido_id}"})
    return _insertar(pedido_id, linea_id, "modelo", r["result"], origen_id=base["id"])


def _descargar(url: str, nombre: str) -> str:
    CARPETA.mkdir(parents=True, exist_ok=True)
    r = httpx.get(url, timeout=120, follow_redirects=True)
    r.raise_for_status()
    (CARPETA / nombre).write_bytes(r.content)
    return nombre


def _url_estado(m: dict) -> str:
    if m["tipo"] == "edicion":
        return f"{BASE}/v1/image-to-image/{m['meshy_id']}"
    return f"{_ruta_figura()}/{'prototype' if m['tipo'] == 'boceto' else 'build'}/{m['meshy_id']}"


def actualizar_pendientes(pedido_id: int) -> list[dict]:
    """Consulta en Meshy las tareas sin terminar del pedido, descarga lo que esté listo y encadena pasos."""
    for m in [x for x in listar(pedido_id) if x["estado"] in PENDIENTES]:
        try:
            t = _pedir("GET", _url_estado(m))
        except Exception as e:
            log.warning("No se pudo consultar Meshy (%s): %s", m["meshy_id"], e)
            continue
        estado, progreso = t.get("status", m["estado"]), int(t.get("progress") or 0)
        if estado == "SUCCEEDED":
            if m["tipo"] == "modelo":
                archivo = _descargar(t["model_urls"]["glb"], f"pedido{pedido_id}-modelo{m['id']}.glb")
                mini = _descargar(t["thumbnail_url"], f"pedido{pedido_id}-modelo{m['id']}.png") if t.get("thumbnail_url") else ""
                _actualizar(m["id"], estado=estado, progreso=100, archivo=archivo, miniatura=mini,
                            creditos=t.get("consumed_credits", m["creditos"]))
                db.anotar(pedido_id, "Meshy terminó el modelo 3D", "Meshy")
            else:
                archivo = _descargar(t["image_urls"][0], f"pedido{pedido_id}-{m['tipo']}{m['id']}.png")
                _actualizar(m["id"], estado=estado, progreso=100, archivo=archivo,
                            creditos=t.get("consumed_credits", m["creditos"]))
                if m["tipo"] == "edicion":       # la imagen editada se convierte en un boceto nuevo
                    generar_boceto(pedido_id, m["linea_id"], _data_uri(archivo), origen_id=m["id"],
                                   nota=m["instrucciones"])
                else:
                    db.anotar(pedido_id, "Boceto listo para revisar", "Meshy")
        elif estado in ("FAILED", "CANCELED"):
            err = (t.get("task_error") or {}).get("message", estado) if isinstance(t.get("task_error"), dict) else estado
            _actualizar(m["id"], estado=estado, error=str(err)[:300], creditos=0)
            db.anotar(pedido_id, f"Meshy no pudo terminar ({m['tipo']}): {err}", "Meshy")
        else:
            _actualizar(m["id"], estado=estado, progreso=progreso)
    return listar(pedido_id)


def resumen(pedido_id: int) -> str | None:
    """Estado del pedido para el campo 'modelo': generando | revisar | None."""
    ms = listar(pedido_id)
    if not ms:
        return None
    return "generando" if any(m["estado"] in PENDIENTES for m in ms) else "revisar"
